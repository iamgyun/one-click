using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using JsonMap = System.Collections.Generic.Dictionary<string, object>;

// Per-window state. Only the launcher can claim a code or send a frozen final answer.
// The WebView receives a limited status projection, never a token or raw API response.
internal sealed class AnswerClient : IDisposable
{
    internal const string Version = "incident-response.v1";
    private static readonly string[] Questions = { "11", "12", "13", "14", "15", "18", "22", "23", "25", "26" };
    private readonly HttpClient http;
    private readonly Func<long> monotonicTicks;
    private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 16384, RecursionLimit = 10 };
    private string token, session, lease, payload, requestKey, error;
    private long firstSendTicks;
    private object receipt;
    private bool disposed;

    internal string State { get; private set; }
    internal bool CanPair { get { return !disposed && (State == "offline" || State == "paired"); } }

    internal AnswerClient(string origin)
        : this(origin, new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false },
               Stopwatch.GetTimestamp) { }

    internal AnswerClient(string origin, HttpMessageHandler handler, Func<long> monotonicTicks)
    {
        Uri root;
        if (!Uri.TryCreate(origin, UriKind.Absolute, out root) || root.Scheme != Uri.UriSchemeHttps ||
            root.UserInfo.Length != 0 || root.AbsolutePath != "/" || root.Query.Length != 0 || root.Fragment.Length != 0)
            throw new ArgumentException("Expected a fixed HTTPS origin.");
        http = new HttpClient(handler) {
            BaseAddress = root, Timeout = TimeSpan.FromSeconds(10), MaxResponseContentBufferSize = 16384
        };
        this.monotonicTicks = monotonicTicks;
        State = "offline";
    }

    private static string Normalize(string code)
    {
        return (code ?? "").Trim().Replace("-", "").ToUpperInvariant();
    }

    internal static bool ValidCode(string code)
    {
        return Regex.IsMatch(Normalize(code), @"\A[0-9A-HJKMNP-TV-Z]{12}\z");
    }

    internal object Status()
    {
        return receipt ?? new { type = "session", state = State, error = error };
    }

    private object SetState(string state, string code = null)
    {
        State = state;
        error = code;
        if (state == "offline" || state == "checkWeb" || state == "submitted")
            token = payload = requestKey = null;
        // A lost connection must not let a different session inherit this run's answers.
        if (disposed || state == "checkWeb" || state == "submitted")
            session = lease = null;
        return Status();
    }

    private static T Field<T>(JsonMap map, string key)
    {
        object value;
        if (map == null || !map.TryGetValue(key, out value) || !(value is T)) throw new InvalidDataException();
        return (T)value;
    }

    private static string Id(JsonMap map, string key)
    {
        Guid id;
        if (!Guid.TryParseExact(Field<string>(map, key), "D", out id) || id == Guid.Empty)
            throw new InvalidDataException();
        return id.ToString("D");
    }

    // v1 timestamps are UTC. The server checks the lease on claim and on each new
    // submission. A guest VM's wall clock may be wrong or jump after a snapshot.
    private static void RequireUtcTimestamp(JsonMap map, string key)
    {
        string text = Field<string>(map, key);
        DateTimeOffset value;
        if (!Regex.IsMatch(text, @"\A[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,7})?(?:Z|\+00:00)\z") ||
            !DateTimeOffset.TryParse(text, CultureInfo.InvariantCulture, DateTimeStyles.None, out value))
            throw new InvalidDataException();
    }

    // Reject implicit conversions, extraneous fields and empty or duplicated choices.
    private static int[] Choices(JsonMap map, string key, int maxId, int maxCount)
    {
        var raw = Field<object[]>(map, key);
        if (raw.Length == 0 || raw.Length > maxCount || raw.Any(x => !(x is int)))
            throw new InvalidDataException();
        var items = raw.Cast<int>().OrderBy(x => x).ToArray();
        if (items[0] < 0 || items.Last() > maxId || items.Distinct().Count() != items.Length)
            throw new InvalidDataException();
        return items;
    }

    private string Snapshot(string raw)
    {
        if (String.IsNullOrEmpty(raw) || Encoding.UTF8.GetByteCount(raw) > 8192) throw new InvalidDataException();
        var dto = json.DeserializeObject(raw) as JsonMap;
        var answers = Field<JsonMap>(dto, "answers");
        var final = Field<JsonMap>(dto, "final_choice");
        if (dto.Count != 2 || answers.Count != Questions.Length || final.Count != 1)
            throw new InvalidDataException();
        var validated = new Dictionary<string, int[]>();
        foreach (string id in Questions)
            validated[id] = id == "22" ? Choices(answers, id, 3, 4) : Choices(answers, id, 2, 1);
        return json.Serialize(new {
            contract_version = Version, scenario_id = "incident-response", session_id = session, lease_id = lease,
            answers = validated, final_choice = new Dictionary<string, int[]> { { "28", Choices(final, "28", 1, 1) } }
        });
    }

    // Only known error identifiers cross the native boundary.
    private static string ErrorCode(JsonMap data)
    {
        object item;
        if (data != null && data.TryGetValue("error", out item) && item is JsonMap &&
            ((JsonMap)item).TryGetValue("code", out item))
        {
            switch (item as string)
            {
                case "PAIRING_INVALID": case "CONTRACT_VERSION_MISMATCH": case "CONTRACT_NOT_PINNED":
                case "SESSION_NOT_ACTIVE": case "SESSION_EXPIRED": case "SESSION_FORBIDDEN":
                case "SUBMISSION_AUTH_REQUIRED": case "IDEMPOTENCY_CONFLICT": case "RESULT_ALREADY_SUBMITTED":
                case "VALIDATION_ERROR": case "RATE_LIMITED": case "DATABASE_UNAVAILABLE":
                    return (string)item;
            }
        }
        return "INVALID_RESPONSE";
    }

    private async Task<object> PostAsync(bool pairing, string body, bool retry = false)
    {
        var path = pairing ? "/api/session/answer-pairings/claim" : "/api/session/answers";
        try
        {
            using (var request = new HttpRequestMessage(HttpMethod.Post, path))
            {
                request.Headers.CacheControl = new CacheControlHeaderValue { NoStore = true };
                request.Content = new StringContent(body, Encoding.UTF8, "application/json");
                if (!pairing)
                {
                    request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", token);
                    request.Headers.Add("Idempotency-Key", requestKey);
                }
                using (var response = await http.SendAsync(request))
                {
                    if (disposed) return Status();
                    var status = (int)response.StatusCode;
                    var content = response.Content;
                    JsonMap data = null;
                    if (content != null && content.Headers.ContentType != null &&
                        content.Headers.ContentType.MediaType == "application/json")
                    {
                        string raw = await content.ReadAsStringAsync();
                        if (disposed) return Status();
                        data = json.DeserializeObject(raw) as JsonMap;
                    }
                    if (status == 200 || (!pairing && status == 201))
                        return pairing ? AcceptGrant(data) : AcceptReceipt(data);
                    var code = ErrorCode(data);
                    if (pairing) return SetState("offline", code);
                    // A reissued code revokes the previous grant. Only an explicit rejection
                    // of the first request is unambiguous. A retry might follow a saved result.
                    if (!retry && status == 401 && code == "SUBMISSION_AUTH_REQUIRED")
                        return SetState("offline", code);
                    if (status == 408 || status == 429 || status >= 500) return Uncertain(code);
                    return SetState("checkWeb", code);
                }
            }
        }
        catch (Exception ex)
        {
            if (disposed) return Status();
            if (!(ex is TaskCanceledException || ex is HttpRequestException || ex is IOException ||
                  ex is ArgumentException || ex is InvalidDataException || ex is InvalidOperationException ||
                  ex is FormatException)) throw;
            string code = ex is TaskCanceledException || ex is HttpRequestException ? "NETWORK_ERROR" : "INVALID_RESPONSE";
            return pairing ? SetState("offline", code) : Uncertain(code);
        }
    }

    private object AcceptGrant(JsonMap grant)
    {
        if (Field<string>(grant, "contract_version") != Version)
            return SetState("offline", "CONTRACT_VERSION_MISMATCH");
        string bearer = Field<string>(grant, "submission_token");
        if (!Regex.IsMatch(bearer, @"\A[A-Za-z0-9._~+/-]{32,512}={0,2}\z")) throw new InvalidDataException();
        string nextSession = Id(grant, "session_id"), nextLease = Id(grant, "lease_id");
        if (session != null && (session != nextSession || lease != nextLease))
            return SetState("offline", "PAIRING_SESSION_MISMATCH");
        RequireUtcTimestamp(grant, "expires_at");
        session = nextSession;
        lease = nextLease;
        token = bearer;
        return SetState("paired");
    }

    private object AcceptReceipt(JsonMap data)
    {
        var record = Field<JsonMap>(data, "submission");
        Id(record, "submission_id");
        RequireUtcTimestamp(record, "submitted_at");
        if (Id(record, "session_id") != session || Id(record, "lease_id") != lease ||
            Field<string>(record, "contract_version") != Version || Field<string>(record, "status") != "submitted" ||
            Field<string>(record, "source") != "guide_choices") throw new InvalidDataException();
        string ending = Field<string>(record, "ending_stage_id");
        int index = Array.IndexOf(new[] { "29", "30", "31", "32", "33" }, ending);
        if (index < 0 || Field<string>(record, "ending_id") != "END_0" + (index + 1))
            throw new InvalidDataException();
        var score = Field<JsonMap>(record, "score");
        int a = Field<int>(score, "account_protection"), r = Field<int>(score, "ransomware_response");
        if (a < 0 || a > 50 || r < 0 || r > 50 || a % 10 != 0 || r % 10 != 0 ||
            Field<int>(score, "total") != a + r || Field<int>(score, "max") != 100)
            throw new InvalidDataException();
        receipt = new { type = "session", state = "submitted", ending_stage_id = ending,
            score = new { account_protection = a, ransomware_response = r, total = a + r } };
        return SetState("submitted");
    }

    internal Task<object> ClaimAsync(string code)
    {
        if (!CanPair) return Task.FromResult(Status());
        if (!ValidCode(code)) return Task.FromResult(SetState("offline", "PAIRING_INVALID"));
        SetState("offline");
        SetState("pairing");
        return PostAsync(true, json.Serialize(new { pairing_code = Normalize(code) }));
    }

    internal Task<object> SubmitAsync(string answersJson)
    {
        if (disposed || State != "paired") return Task.FromResult(Status());
        try { payload = Snapshot(answersJson); }
        catch (Exception ex)
        {
            if (!(ex is ArgumentException || ex is InvalidDataException || ex is InvalidOperationException)) throw;
            return Task.FromResult(SetState("paired", "VALIDATION_ERROR"));
        }
        requestKey = Guid.NewGuid().ToString("D");
        firstSendTicks = monotonicTicks();
        SetState("sending");
        return PostAsync(false, payload);
    }

    // The request may already have committed. Never mint a new key, refresh the grant or
    // mutate the body here, even if the lease expires while waiting for a receipt.
    private bool CanRetry()
    {
        return monotonicTicks() - firstSendTicks < 120L * Stopwatch.Frequency;
    }

    private object Uncertain(string code)
    {
        return SetState(CanRetry() ? "retry" : "checkWeb", code);
    }

    internal Task<object> RetryAsync()
    {
        if (disposed || State != "retry") return Task.FromResult(Status());
        if (!CanRetry()) return Task.FromResult(SetState("checkWeb", "RECEIPT_TIMEOUT"));
        SetState("sending");
        return PostAsync(false, payload, retry: true);
    }

    public void Dispose()
    {
        if (disposed) return;
        disposed = true;
        receipt = null;
        SetState("offline");
        http.Dispose();
    }
}
