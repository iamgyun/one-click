using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

// In-process transport for issue #9. No browser, VM, secrets or live endpoints.
internal static class AnswerClientTests
{
    private const string Origin = "https://guide.test";
    private const string Session = "11111111-1111-4111-8111-111111111111";
    private const string Lease = "22222222-2222-4222-8222-222222222222";
    private const string Code = "7K2MX9Q4RC6D";
    private const string NewCode = "VQPTAT7ZGDX5";
    private static readonly string Grant = new string('x', 43);
    private static readonly string NewGrant = new string('y', 43);
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    private static readonly DateTimeOffset Start = new DateTimeOffset(2027, 1, 1, 9, 0, 0, TimeSpan.Zero);
    private static readonly string Answers = @"{""answers"":{""11"":[2],""12"":[1],""13"":[2],""14"":[2],""15"":[0],
        ""18"":[0],""22"":[2,0,1],""23"":[0],""25"":[1],""26"":[2]},""final_choice"":{""28"":[0]}}";

    private static void Check(bool ok, string what)
    {
        if (!ok) throw new Exception("Failed: " + what);
    }

    private static string Status(object data)
    {
        string status = Json.Serialize(data);
        Check(!status.Contains(Grant) && !status.Contains(NewGrant) && !status.Contains(Code) &&
            !status.Contains(NewCode) && !status.Contains(Lease) &&
            !status.Contains(Session), "only sanitized status should reach the WebView");
        return status;
    }

    private static HttpResponseMessage Reply(int status, object data)
    {
        return new HttpResponseMessage((HttpStatusCode)status) {
            Content = new StringContent(Json.Serialize(data), Encoding.UTF8, "application/json")
        };
    }

    private static object Claim(string version = AnswerClient.Version, string session = Session,
                                string lease = Lease, string token = null, string expiresAt = null)
    {
        return new { session_id = session, lease_id = lease, submission_token = token ?? Grant,
            expires_at = expiresAt ?? Start.AddSeconds(30).ToString("o"), contract_version = version };
    }

    private static object Receipt(string lease = Lease)
    {
        return new { submission = new {
            session_id = Session, lease_id = lease, submission_id = "44444444-4444-4444-8444-444444444444",
            status = "submitted", source = "guide_choices", submitted_at = Start.ToString("o"),
            contract_version = AnswerClient.Version, ending_id = "END_02", ending_stage_id = "30",
            score = new { account_protection = 50, ransomware_response = 40, total = 90, max = 100 }
        } };
    }

    private sealed class Server : HttpMessageHandler
    {
        internal long Ticks;
        internal DateTimeOffset GuestTime = Start;

        internal void Advance(int elapsedSeconds, int guestAdjustmentSeconds)
        {
            Ticks += Stopwatch.Frequency * elapsedSeconds;
            GuestTime = GuestTime.AddSeconds(elapsedSeconds + guestAdjustmentSeconds);
        }

        internal readonly List<string> Bodies = new List<string>();
        internal readonly List<string> Keys = new List<string>();
        internal Func<Task<HttpResponseMessage>> Next = () => Task.FromResult(Reply(200, Claim()));
        internal string ExpectedCode = Code, ExpectedGrant = Grant;
        internal int Calls;

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken cancel)
        {
            Calls++;
            Check(req.Method == HttpMethod.Post && req.Headers.CacheControl.NoStore &&
                  !req.Headers.Contains("Cookie"), "request metadata");
            var body = await req.Content.ReadAsStringAsync();
            if (req.RequestUri.AbsoluteUri == Origin + "/api/session/answer-pairings/claim")
            {
                Check(req.Headers.Authorization == null && !req.Headers.Contains("Idempotency-Key"), "claim headers");
                Check(body == Json.Serialize(new { pairing_code = ExpectedCode }), "claim body");
            }
            else
            {
                Check(req.RequestUri.AbsoluteUri == Origin + "/api/session/answers", "submission destination");
                Check(req.Headers.Authorization.ToString() == "Bearer " + ExpectedGrant, "grant");
                var key = req.Headers.GetValues("Idempotency-Key").Single();
                Guid parsed;
                Check(Guid.TryParseExact(key, "D", out parsed), "request key");
                var map = Json.Deserialize<Dictionary<string, object>>(body);
                Check(map.Count == 6 && (string)map["session_id"] == Session && (string)map["lease_id"] == Lease &&
                    (string)map["contract_version"] == AnswerClient.Version && (string)map["scenario_id"] == "incident-response",
                    "bound metadata");
                Check(body.Contains(@"""22"":[0,1,2]") && body.Contains(@"""28"":[0]") &&
                    !body.Contains(Grant) && !body.Contains(NewGrant),
                    "canonical selections");
                Bodies.Add(body);
                Keys.Add(key);
            }
            return await Next();
        }
    }

    private static Task<HttpResponseMessage> RejectedGrant()
    {
        return Task.FromResult(Reply(401, new { error = new { code = "SUBMISSION_AUTH_REQUIRED" } }));
    }

    private static async Task TestPairingRecovery()
    {
        foreach (string scenario in new[] { "reissue", "invalidCode", "revokedGrant" })
        {
            var server = new Server();
            using (var client = new AnswerClient(Origin, server, () => server.Ticks))
            {
                Status(await client.ClaimAsync(Code));
                Check(client.State == "paired", "initial pairing");
                if (scenario == "invalidCode")
                {
                    server.ExpectedCode = "R8TQ95BVK3DS";
                    server.Next = () => Task.FromResult(Reply(403, new { error = new { code = "PAIRING_INVALID" } }));
                    Check(Status(await client.ClaimAsync(server.ExpectedCode)).Contains("PAIRING_INVALID") &&
                        client.State == "offline", "failed replacement drops old grant");
                    // A failed claim must not erase the original session or lease binding.
                    foreach (bool changeSession in new[] { true, false })
                    {
                        server.ExpectedCode = changeSession ? "A6MS5F8DE4G8" : "B9KEN3JHA2C9";
                        var other = changeSession ? Claim(session: Lease) : Claim(lease: Session);
                        server.Next = () => Task.FromResult(Reply(200, other));
                        Check(Status(await client.ClaimAsync(server.ExpectedCode)).Contains("PAIRING_SESSION_MISMATCH") &&
                            client.State == "offline", "replacement must match both identifiers");
                    }
                }
                if (scenario == "revokedGrant")
                {
                    server.Next = RejectedGrant;
                    Check(Status(await client.SubmitAsync(Answers)).Contains("SUBMISSION_AUTH_REQUIRED") &&
                        client.State == "offline", "explicit rejection on first POST permits re-pairing");
                }

                int writes = scenario == "revokedGrant" ? 1 : 0;
                server.ExpectedCode = NewCode;
                server.Next = () => Task.FromResult(Reply(200, Claim(token: NewGrant)));
                Status(await client.ClaimAsync(NewCode));
                Check(client.State == "paired" && server.Bodies.Count == writes, "re-pair without auto-submit");
                server.ExpectedGrant = NewGrant;
                server.Next = () => Task.FromResult(Reply(201, Receipt()));
                Status(await client.SubmitAsync(Answers));
                Check(client.State == "submitted" && server.Bodies.Count == writes + 1, "submit with new grant");
            }
        }
    }

    private static async Task TestRejectedRetry()
    {
        var server = new Server();
        using (var client = new AnswerClient(Origin, server, () => server.Ticks))
        {
            await client.ClaimAsync(Code);
            server.Next = () => { throw new TaskCanceledException(); };
            Status(await client.SubmitAsync(Answers));
            Check(client.State == "retry", "first POST may have committed");
            server.Next = RejectedGrant;
            Status(await client.RetryAsync());
            Check(client.State == "checkWeb", "rejected retry cannot unlock an uncertain submission");
            await client.ClaimAsync(NewCode);
            await client.SubmitAsync(Answers);
            await client.RetryAsync();
            Check(server.Calls == 3 && server.Bodies.Count == 2 && server.Bodies.Distinct().Count() == 1 &&
                server.Keys.Distinct().Count() == 1 && client.State == "checkWeb", "no new claim or write after retry rejection");
        }
    }

    private static async Task TestServerTime()
    {
        // Keep the host's clock untouched. Shift the server's timestamps instead.
        foreach (int skew in new[] { 60, 25 })
        {
            var server = new Server();
            var serverTime = DateTimeOffset.UtcNow.AddSeconds(-skew);
            var expires = serverTime.AddSeconds(skew == 60 ? 30 : 20);
            server.Next = () => Task.FromResult(Reply(200, Claim(expiresAt: expires.ToString("o"))));
            using (var client = new AnswerClient(Origin, server, () => server.Ticks))
            {
                await client.ClaimAsync(Code);
                Check(client.State == "paired", "server accepted claim despite guest clock skew");
                server.Next = () => Task.FromResult(Reply(201, Receipt()));
                await client.SubmitAsync(Answers);
                Check(server.Bodies.Count == 1 && client.State == "submitted", "guest time cannot block a valid POST");
            }
        }

        var expired = new Server();
        using (var client = new AnswerClient(Origin, expired, () => expired.Ticks))
        {
            expired.Next = () => Task.FromResult(Reply(200, Claim(expiresAt: "invalid")));
            Check(Status(await client.ClaimAsync(Code)).Contains("INVALID_RESPONSE") &&
                client.State == "offline", "malformed expiry cannot complete pairing");
            expired.Next = () => Task.FromResult(Reply(200, Claim()));
            await client.ClaimAsync(Code);
            expired.Next = () => Task.FromResult(Reply(409, new { error = new { code = "SESSION_EXPIRED" } }));
            Check(Status(await client.SubmitAsync(Answers)).Contains("SESSION_EXPIRED") &&
                client.State == "checkWeb" && expired.Bodies.Count == 1, "respect server expiry");
        }
    }

    private static async Task TestRetryWindow()
    {
        var server = new Server { Ticks = 600L * Stopwatch.Frequency };
        using (var client = new AnswerClient(Origin, server, () => server.Ticks))
        {
            await client.ClaimAsync(Code);
            server.Next = () => { throw new TaskCanceledException(); };
            long start = server.Ticks;
            await client.SubmitAsync(Answers);
            // The old wall-clock deadline has passed, but only five seconds elapsed.
            server.Advance(5, 120);
            await client.RetryAsync();
            Check(server.GuestTime > Start.AddSeconds(120) && client.State == "retry" &&
                server.Bodies.Count == 2, "a forward guest clock adjustment cannot stop retry");
            server.Ticks = start + 120L * Stopwatch.Frequency - 1;
            await client.RetryAsync();
            Check(server.Bodies.Count == 3 && server.Keys.Distinct().Count() == 1, "retry before deadline");
            server.Ticks++;
            Check(Status(await client.RetryAsync()).Contains("RECEIPT_TIMEOUT") &&
                client.State == "checkWeb" && server.Bodies.Count == 3, "fixed deadline from first POST");
        }
    }

    private static async Task TestReceiptTime()
    {
        foreach (int status in new[] { 201, 200 })
        foreach (string bad in new[] { null, "bad", "2026-02-30T12:00:00Z", "2026-12-30", "2026-12-30T14:12:00" })
        {
            var server = new Server();
            using (var client = new AnswerClient(Origin, server, () => server.Ticks))
            {
                await client.ClaimAsync(Code);
                var data = (Dictionary<string, object>)Json.DeserializeObject(Json.Serialize(Receipt()));
                var submission = (Dictionary<string, object>)data["submission"];
                if (bad == null) submission.Remove("submitted_at");
                else submission["submitted_at"] = bad;
                if (status == 200)
                {
                    server.Next = () => { throw new TaskCanceledException(); };
                    await client.SubmitAsync(Answers);
                    server.Next = () => Task.FromResult(Reply(200, data));
                    await client.RetryAsync();
                }
                else
                {
                    server.Next = () => Task.FromResult(Reply(201, data));
                    await client.SubmitAsync(Answers);
                }
                Check(client.State == "retry" && Status(client.Status()).Contains("INVALID_RESPONSE"),
                    "invalid submitted_at cannot confirm a result");
                submission["submitted_at"] = "2027-01-01T09:00:00Z";
                server.Next = () => Task.FromResult(Reply(200, data));
                await client.RetryAsync();
                Check(client.State == "submitted" && server.Keys.Distinct().Count() == 1 &&
                    server.Bodies.Distinct().Count() == 1, "valid UTC receipt confirms same request");
            }
        }
    }

    private static async Task Run()
    {
        foreach (string origin in new[] { "http://guide.test", "https://guide.test/a", "https://guide.test/?x=1" })
        {
            try { using (new AnswerClient(origin)) {} throw new Exception("Unexpected origin"); }
            catch (ArgumentException) {}
        }

        var server = new Server();
        using (var client = new AnswerClient(Origin, server, () => server.Ticks))
        {
            await client.SubmitAsync(Answers);
            await client.ClaimAsync("INVALID-CODE");
            Check(server.Calls == 0 && client.State == "offline", "unpaired and invalid input");
            server.Next = () => Task.FromResult(Reply(200, Claim("incident-response.v2")));
            Check(Status(await client.ClaimAsync(Code)).Contains("CONTRACT_VERSION_MISMATCH"), "version rejection");
            server.Next = () => Task.FromResult(Reply(403, new { error = new { code = Grant, message = Code } }));
            Check(Status(await client.ClaimAsync(Code)).Contains("INVALID_RESPONSE"), "unexpected API error not echoed");
            server.Next = () => Task.FromResult(Reply(200, Claim()));
            Status(await client.ClaimAsync(" 7k2m-x9q4-rc6d "));
            Check(client.State == "paired", "code normalization");
            foreach (string bad in new[] {
                Answers.Replace("[2,0,1]", "[]"), Answers.Replace("[2,0,1]", "[0,0]"),
                Answers.Replace("[2,0,1]", "[4]"), Answers.Replace("[2,0,1]", "[true]"),
                Answers.Replace("[2]", "[\"2\"]"), Answers.Replace("[2]", "[2.0]"),
                Answers.Replace("[2]", "[1,2]"), Answers.Replace("\"11\"", "\"19\""),
                Answers.Replace("\"28\":[0]", "\"28\":[2]"), Answers.Replace("\"answers\"", "\"score\":100,\"answers\"")
            })
                Check(Status(await client.SubmitAsync(bad)).Contains("VALIDATION_ERROR"), "DTO validation");
            Check(server.Bodies.Count == 0 && client.State == "paired", "bad data stays local");

            var wait = new TaskCompletionSource<HttpResponseMessage>();
            var started = new TaskCompletionSource<bool>();
            server.Next = () => { started.TrySetResult(true); return wait.Task; };
            var first = client.SubmitAsync(Answers);
            if (await Task.WhenAny(started.Task, first, Task.Delay(3000)) != started.Task)
                throw new Exception("Submission did not start in state " + client.State);
            await client.SubmitAsync(Answers);
            await client.ClaimAsync(Code);
            Check(client.State == "sending" && server.Bodies.Count == 1, "no overlapping writes");
            wait.SetException(new HttpRequestException(Grant));
            Check(Status(await first).Contains("NETWORK_ERROR") && client.State == "retry", "lost acknowledgement");
            await client.SubmitAsync(Answers.Replace("[2]", "[1]"));
            server.Ticks = 60L * Stopwatch.Frequency;
            server.Next = () => Task.FromResult(Reply(503, new { error = new { code = "DATABASE_UNAVAILABLE" } }));
            Status(await client.RetryAsync());
            server.Next = () => Task.FromResult(Reply(200, Receipt()));
            string confirmation = Status(await client.RetryAsync());
            Check(client.State == "submitted" && confirmation.Contains("\"total\":90") &&
                confirmation.Contains("\"ending_stage_id\":\"30\""), "receipt after lease expiry");
            await client.SubmitAsync(Answers);
            await client.ClaimAsync(Code);
            await client.RetryAsync();
            Check(server.Bodies.Count == 3 && server.Keys.Distinct().Count() == 1 && server.Bodies.Distinct().Count() == 1,
                "immutable retry and read-only success");
        }

        foreach (string scenario in new[] { "created", "conflict", "invalidReceipt", "timeout" })
        {
            server = new Server();
            using (var client = new AnswerClient(Origin, server, () => server.Ticks))
            {
                await client.ClaimAsync(Code);
                server.Next = () => {
                    if (scenario == "conflict")
                        return Task.FromResult(Reply(409, new { error = new { code = "RESULT_ALREADY_SUBMITTED" } }));
                    if (scenario == "timeout") throw new TaskCanceledException();
                    return Task.FromResult(Reply(201, Receipt(scenario == "created" ? Lease : Session)));
                };
                Status(await client.SubmitAsync(Answers));
                if (scenario == "created") Check(client.State == "submitted", "created");
                else if (scenario == "conflict") Check(client.State == "checkWeb", "existing result");
                else
                {
                    Check(client.State == "retry", "unknown outcome");
                    server.Ticks = 120L * Stopwatch.Frequency;
                    await client.RetryAsync();
                    Check(client.State == "checkWeb" && server.Bodies.Count == 1, "receipt window timeout");
                }
            }
        }
        await TestPairingRecovery();
        await TestRejectedRetry();
        await TestServerTime();
        await TestRetryWindow();
        await TestReceiptTime();
        Console.WriteLine("PASS | claim, re-pair, v1 DTO, 90/END_02, duplicate clicks, clock skew, monotonic retries, receipt checks");
    }

    private static int Main()
    {
        try { Run().GetAwaiter().GetResult(); return 0; }
        catch (Exception ex) { Console.Error.WriteLine(ex); return 1; }
    }
}
