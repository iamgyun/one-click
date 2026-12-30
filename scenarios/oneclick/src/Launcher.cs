using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("ONECLICK")]
[assembly: AssemblyProduct("ONECLICK")]
[assembly: AssemblyDescription("새보다 먼저 온 이유 / Why I Got Here Before the Birds")]

internal static class Launcher
{
    internal const string Title = "ONECLICK  |  새보다 먼저 온 이유";
    internal const string EnglishTitle = "ONECLICK  |  Why I Got Here Before the Birds";
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int SetCurrentProcessExplicitAppUserModelID(string appId);
    internal static bool Check;
    internal static string Storage;

    internal static byte[] Resource(string name)
    {
        using (var resource = typeof(Launcher).Assembly.GetManifestResourceStream(name))
        {
            if (resource == null || resource.Length == 0) throw new InvalidDataException(name);
            using (var reader = new BinaryReader(resource))
                return reader.ReadBytes(checked((int)resource.Length));
        }
    }

    private static Assembly Resolve(object sender, ResolveEventArgs e)
    {
        string name = new AssemblyName(e.Name).Name;
        if (name != "Microsoft.Web.WebView2.Core" && name != "Microsoft.Web.WebView2.WinForms") return null;
        return Assembly.Load(Resource(name + ".dll"));
    }

    // One SDK version per directory. Never replace a pre-existing file with different bytes.
    private static FileStream OpenLoader()
    {
        const string name = "WebView2Loader.dll";
        byte[] data = Resource(name);
        for (int i = 0; i < 2; i++)
        {
            string folder = Path.Combine(Storage, i == 0 ? "SDK-1.0.3537.50-x64" : Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(folder);
            if ((File.GetAttributes(folder) & FileAttributes.ReparsePoint) != 0) continue;
            string path = Path.Combine(folder, name);
            try
            {
                if (!File.Exists(path))
                    using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write))
                        output.Write(data, 0, data.Length);
                if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) continue;
                var file = File.OpenRead(path);
                bool matches = false;
                try
                {
                    using (var reader = new BinaryReader(file, System.Text.Encoding.UTF8, true))
                        matches = file.Length == data.Length && reader.ReadBytes(data.Length).SequenceEqual(data);
                    if (matches) return file;
                }
                finally { if (!matches) file.Dispose(); }
            }
            catch (IOException) { if (i != 0) throw; }
        }
        throw new InvalidDataException(name);
    }

    internal static void Fail(Exception error)
    {
        Environment.ExitCode = 1;
        if (Check)
        {
            if (Storage != null && Directory.Exists(Storage))
                File.WriteAllText(Path.Combine(Storage, "check.log"), error.ToString());
            return;
        }
        MessageBox.Show("안내 창을 열 수 없습니다. Microsoft Edge WebView2 런타임이 설치되어 있는지 확인해 주세요.\n\n" +
            "배포 폴더의 gamestart.html을 브라우저에서 직접 열어도 체험을 진행할 수 있습니다.\n\n" + error.Message,
            Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
    }

    [STAThread]
    private static int Main(string[] args)
    {
        Check = args.Length == 1 && args[0] == "--check";
        if (args.Length != 0 && !Check) return 2;
        try
        {
            Storage = Check ? Path.Combine(Path.GetTempPath(), "OneClickCheck") :
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "OneClickGuide");
            Directory.CreateDirectory(Storage);
            if ((File.GetAttributes(Storage) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("안내 창 데이터를 저장할 수 없습니다.");
            if (Check)
            {
                Environment.ExitCode = 1;
                File.WriteAllText(Path.Combine(Storage, "check.log"), "Starting WebView2");
            }
            AppDomain.CurrentDomain.AssemblyResolve += Resolve;
            SetCurrentProcessExplicitAppUserModelID("OneClick.Guide");
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var loader = OpenLoader()) Run(Path.GetDirectoryName(loader.Name));
        }
        catch (Exception error) { Fail(error); }
        return Environment.ExitCode;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static void Run(string folder)
    {
        CoreWebView2Environment.SetLoaderDllFolderPath(folder);
        using (var form = new GuideWindow())
        {
            if (!Check) { Application.Run(form); return; }
            // The build-time test owns a message loop and creates no visible window.
            var handle = form.Handle;
            form.BeginInvoke(new Action(form.Start));
            Application.Run();
        }
    }
}

internal sealed class GuideWindow : Form
{
    private const string Home = "https://oneclick.invalid/?compact=1";
    private readonly WebView2 browser = new WebView2();
    private readonly HashSet<string> sources = new HashSet<string>(StringComparer.Ordinal);
    private readonly Timer timeout = new Timer { Interval = 35000 };
    private readonly byte[] page = Launcher.Resource("gamestart.html");
    private readonly AnswerClient answers = CreateAnswerClient();
    private readonly JavaScriptSerializer messages = new JavaScriptSerializer { MaxJsonLength = 8192, RecursionLimit = 8 };
    private bool handlingMessage;

    private readonly Icon appIcon;
    private bool pinEnabled, updatingBounds, updateQueued;

    // Ask Windows for the current primary work area, excluding the taskbar on any edge.
    [StructLayout(LayoutKind.Sequential)]
    private struct WorkRect { internal int Left, Top, Right, Bottom; }

    [DllImport("user32.dll", EntryPoint = "SystemParametersInfoW")]
    private static extern bool GetWorkArea(uint action, uint parameter, out WorkRect area, uint flags);

    [DllImport("user32.dll", EntryPoint = "GetWindowLongW")]
    private static extern int GetWindowStyle(IntPtr handle, int index);

    private Rectangle GuideBounds()
    {
        const uint SPI_GETWORKAREA = 0x0030;
        WorkRect work;
        Rectangle area = GetWorkArea(SPI_GETWORKAREA, 0, out work, 0)
            ? Rectangle.FromLTRB(work.Left, work.Top, work.Right, work.Bottom)
            : Screen.PrimaryScreen.WorkingArea;
        float scale;
        using (Graphics graphics = CreateGraphics()) scale = graphics.DpiX / 96f;
        Func<int, int> px = n => (int)Math.Round(n * scale);
        int margin = Math.Min(px(14), Math.Min(area.Width, area.Height) / 16);
        Size size = SizeFromClientSize(new Size(px(400), px(554)));
        size.Width = Math.Min(size.Width, Math.Max(1, area.Width - margin * 2));
        size.Height = Math.Min(size.Height, Math.Max(1, area.Height - margin * 2));
        return new Rectangle(area.Right - size.Width - margin, area.Top + margin, size.Width, size.Height);
    }

    private void PinGuide()
    {
        if (IsDisposed || Disposing || WindowState != FormWindowState.Normal || updatingBounds) return;
        updatingBounds = true;
        try
        {
            Rectangle target = GuideBounds();
            if (Bounds != target) Bounds = target;
        }
        finally { updatingBounds = false; }
    }

    // Keep the standard exit shortcut available with a borderless guide.
    protected override bool ProcessCmdKey(ref Message msg, Keys keyData)
    {
        if (keyData == (Keys.Alt | Keys.F4))
        {
            Close();
            return true;
        }
        return base.ProcessCmdKey(ref msg, keyData);
    }

    protected override void WndProc(ref Message message)
    {
        const int WM_SYSCOMMAND = 0x0112, WM_NCHITTEST = 0x0084;
        const int SC_MOVE = 0xF010, SC_SIZE = 0xF000, SC_MAXIMIZE = 0xF030;
        const int HTCAPTION = 2, HTCLIENT = 1;
        if (message.Msg == WM_SYSCOMMAND)
        {
            int command = (int)(message.WParam.ToInt64() & 0xFFF0);
            if (command == SC_MOVE || command == SC_SIZE || command == SC_MAXIMIZE) return;
        }
        base.WndProc(ref message);
        if (message.Msg == WM_NCHITTEST && message.Result == (IntPtr)HTCAPTION)
            message.Result = (IntPtr)HTCLIENT;

        // Reflow once after Windows has finished applying display, DPI or taskbar changes.
        // A minimized window must retain its iconic position until the user restores it.
        const int WM_DISPLAYCHANGE = 0x007E, WM_DPICHANGED = 0x02E0;
        const int WM_SETTINGCHANGE = 0x001A, WM_WINDOWPOSCHANGED = 0x0047;
        if (!pinEnabled || updateQueued || updatingBounds || !IsHandleCreated || Disposing || IsDisposed) return;
        if (message.Msg == WM_DISPLAYCHANGE || message.Msg == WM_DPICHANGED ||
            message.Msg == WM_SETTINGCHANGE || message.Msg == WM_WINDOWPOSCHANGED)
        {
            updateQueued = true;
            BeginInvoke(new Action(() => { updateQueued = false; PinGuide(); }));
        }
    }

    public GuideWindow()
    {
        Text = Launcher.Title;
        using (var stream = new MemoryStream(Launcher.Resource("OneClick.ico"), false))
            appIcon = new Icon(stream, 32, 32);
        Icon = appIcon;
        ShowIcon = true;
        ShowInTaskbar = true;
        AutoScaleMode = AutoScaleMode.None;
        StartPosition = FormStartPosition.Manual;
        FormBorderStyle = FormBorderStyle.None;
        // The WebView owns keyboard focus. The host's WS_TABSTOP bit aliases WS_MAXIMIZEBOX.
        TabStop = false;
        MaximizeBox = false;
        MinimizeBox = false;
        ControlBox = false;
        TopMost = false;
        BackColor = Color.FromArgb(5, 8, 18);
        PinGuide();
        pinEnabled = true;
        browser.Dock = DockStyle.Fill;
        browser.DefaultBackgroundColor = BackColor;
        Controls.Add(browser);
        timeout.Tick += (sender, e) => Stop(new TimeoutException("체험 안내 화면을 여는 시간이 초과되었습니다."));
        if (!Launcher.Check) Shown += (sender, e) => { PinGuide(); Start(); };
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) timeout.Dispose();
        if (disposing && answers != null) answers.Dispose();
        base.Dispose(disposing);
        if (disposing && appIcon != null) appIcon.Dispose();
    }

    // Provisioned by the VM operator. Never take a host from the page, user environment or command line.
    private static AnswerClient CreateAnswerClient()
    {
        if (Launcher.Check) return null;
        try
        {
            string origin = Environment.GetEnvironmentVariable("ONECLICK_PUBLIC_ORIGIN", EnvironmentVariableTarget.Machine);
            if (String.IsNullOrWhiteSpace(origin)) return null;
            // Older Framework defaults may not include TLS 1.2. Preserve OS defaults on newer installations.
            if ((int)System.Net.ServicePointManager.SecurityProtocol != 0)
                System.Net.ServicePointManager.SecurityProtocol = System.Net.SecurityProtocolType.Tls12;
            return new AnswerClient(origin);
        }
        catch (ArgumentException) { return null; }
        catch (System.Security.SecurityException) { return null; }
        catch (NotSupportedException) { return null; }
    }

    private void FromGuide(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (handlingMessage || e.Source != Home || browser.CoreWebView2.Source != Home) return;
        string raw = e.WebMessageAsJson;
        if (raw.Length > messages.MaxJsonLength) return;
        handlingMessage = true;
        // WebView2 callbacks must return before starting the modal dialog's message loop.
        BeginInvoke(new Action(() => HandleMessage(raw)));
    }

    private Task<object> PairAsync(bool english)
    {
        if (!answers.CanPair) return Task.FromResult(answers.Status());
        using (var dialog = new PairingDialog(english, answers.State == "paired"))
        {
            if (dialog.ShowDialog(this) == DialogResult.OK) return answers.ClaimAsync(dialog.Code);
        }
        return Task.FromResult(answers.Status());
    }

    private async void HandleMessage(string raw)
    {
        try
        {
            if (IsDisposed || Disposing || browser.CoreWebView2.Source != Home) return;
            var message = messages.DeserializeObject(raw) as Dictionary<string, object>;
            object type, lang;
            if (message == null || !message.TryGetValue("type", out type)) return;
            message.Remove("type");
            object reply;
            switch (type as string)
            {
                case "pair":
                    if (message.Count != 1 || !message.TryGetValue("lang", out lang) ||
                        !Object.Equals(lang, "ko") && !Object.Equals(lang, "en")) return;
                    if (answers == null) reply = new { type = "session", state = "offline", error = "UNCONFIGURED" };
                    else reply = await PairAsync((string)lang == "en");
                    break;
                case "submit":
                    if (answers == null || message.Count != 2 || !message.ContainsKey("answers") ||
                        !message.ContainsKey("final_choice")) return;
                    reply = await answers.SubmitAsync(messages.Serialize(message));
                    break;
                case "retry":
                    if (answers == null || message.Count != 0) return;
                    reply = await answers.RetryAsync();
                    break;
                default: return;
            }
            if (!IsDisposed && !Disposing && browser.CoreWebView2.Source == Home)
                browser.CoreWebView2.PostWebMessageAsJson(messages.Serialize(reply));
        }
        catch (ArgumentException) { /* Malformed page message. */ }
        catch (InvalidOperationException) { /* Rejected JSON or a closing WebView. */ }
        finally { handlingMessage = false; }
    }

    private void Stop(Exception error)
    {
        if (IsDisposed || Disposing) return;
        timeout.Stop();
        if (error != null) Launcher.Fail(error);
        if (Launcher.Check) Application.ExitThread();
        else Close();
    }

    public async void Start()
    {
        try
        {
            timeout.Start();
            var browserHandle = browser.Handle;
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Launcher.Storage, "WebView2"));
            if (IsDisposed) return;
            await browser.EnsureCoreWebView2Async(env);
            if (IsDisposed) return;
            browser.AllowExternalDrop = false;
            var core = browser.CoreWebView2;
            core.DocumentTitleChanged += (s, e) => {
                Text = core.DocumentTitle.Contains("Why I Got Here Before the Birds")
                    ? Launcher.EnglishTitle : Launcher.Title;
            };
            var settings = core.Settings;
            settings.AreDefaultContextMenusEnabled = false;
            settings.AreDevToolsEnabled = false;
            settings.AreBrowserAcceleratorKeysEnabled = false;
            settings.AreHostObjectsAllowed = false;
            settings.IsWebMessageEnabled = true;
            core.WebMessageReceived += FromGuide;
            settings.IsStatusBarEnabled = false;
            settings.IsPasswordAutosaveEnabled = false;
            settings.IsGeneralAutofillEnabled = false;
            core.PermissionRequested += (s, p) => p.State = CoreWebView2PermissionState.Deny;
            core.DownloadStarting += (s, d) => d.Cancel = true;
            bool initial = true;
            core.NavigationStarting += (s, n) => {
                n.Cancel = !initial || n.Uri != Home;
                if (!n.Cancel) initial = false;
            };
            core.NewWindowRequested += OpenSource;
            core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All,
                CoreWebView2WebResourceRequestSourceKinds.All);
            core.WebResourceRequested += (s, req) => {
                if (req.Request.Uri == Home && req.Request.Method == "GET")
                    req.Response = env.CreateWebResourceResponse(new MemoryStream(page, false), 200, "OK",
                        "Content-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\n" +
                        "Content-Security-Policy: default-src 'none'; script-src 'unsafe-inline'; " +
                        "style-src 'unsafe-inline'; img-src data:; media-src data: blob:; form-action 'none'; base-uri 'none'");
                else req.Response = env.CreateWebResourceResponse(null, 404, "Not Found", "");
            };
            core.NavigationCompleted += Loaded;
            core.Navigate(Home);
        }
        catch (Exception error) { Stop(error); }
    }

    // Only explicit clicks on HTTPS citations from the bundled script may open a browser.
    private void OpenSource(object sender, CoreWebView2NewWindowRequestedEventArgs request)
    {
        request.Handled = true;
        if (Launcher.Check || !request.IsUserInitiated || !sources.Contains(request.Uri)) return;
        Uri uri;
        if (!Uri.TryCreate(request.Uri, UriKind.Absolute, out uri) || uri.Scheme != Uri.UriSchemeHttps) return;
        try { Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true }); }
        catch (Exception) { MessageBox.Show(this, Text == Launcher.Title ? "원문 링크를 열지 못했습니다." : "Could not open the source.", Text); }
    }

    private async void Loaded(object sender, CoreWebView2NavigationCompletedEventArgs e)
    {
        try
        {
            if (IsDisposed || browser.CoreWebView2.Source != Home) return;
            browser.CoreWebView2.NavigationCompleted -= Loaded;
            if (!e.IsSuccess) throw new IOException(e.WebErrorStatus.ToString());
            var core = browser.CoreWebView2;
            string links = await core.ExecuteScriptAsync("book.sources.map(s=>new URL(s.url).href)");
            foreach (string link in new JavaScriptSerializer().Deserialize<string[]>(links)) sources.Add(link);
            if (!Launcher.Check) { timeout.Stop(); return; }
            await Task.Delay(350);
            string valid = await core.ExecuteScriptAsync(
                "(()=>{const b=document.querySelector('#start'),i=document.querySelector('#poster img');" +
                "return b?.textContent.trim()==='GAME START' && b.offsetHeight>0 && i?.naturalWidth>0 " +
                "&& location.search==='?compact=1'})()");
            if (valid != "true") throw new InvalidDataException("GAME START unavailable");
            string size = await core.ExecuteScriptAsync("[innerWidth,innerHeight,devicePixelRatio,book.scenes.length]");
            if (await core.ExecuteScriptAsync("book.scenes.length") != "34")
                throw new InvalidDataException("Expected 34 scenes");
            string start = await core.ExecuteScriptAsync("document.querySelector('#start').getBoundingClientRect().bottom");
            string howTo = await core.ExecuteScriptAsync(
                "(()=>{document.querySelector('#start').click();" +
                "const help=document.querySelector('#howto'),begin=document.querySelector('#begin');" +
                "return help?.offsetHeight>0 && begin?.offsetHeight>0 && !begin.disabled})()");
            if (howTo != "true") throw new InvalidDataException("How-to page or begin button unavailable");
            await core.ExecuteScriptAsync("document.querySelector('#connectSession')?.click()");
            int attempts = 0;
            while (await core.ExecuteScriptAsync("!!document.querySelector('.sessionPanel[data-state=offline][data-error]')") != "true")
            {
                if (++attempts > 50) throw new InvalidDataException("Native pairing status unavailable");
                await Task.Delay(50);
            }
            string first = await core.ExecuteScriptAsync(
                "(()=>{document.querySelector('#begin').click();return scene?.id==='01' && " +
                "document.querySelector('#actions button')?.textContent.trim()==='다음 단계'})()");
            if (first != "true") throw new InvalidDataException("Scene 01 unavailable");
            const string ScoresAtZero =
                "(()=>{const numbers=id=>document.getElementById(id)?.textContent.match(/[0-9]+/g)?.join('/');" +
                "return numbers('liveScore')==='0/100' && numbers('quizCount')==='0/10'})()";
            if (await core.ExecuteScriptAsync(ScoresAtZero) != "true")
                throw new InvalidDataException("Scene 01 score or question counter did not start at zero");
            string bilingual = await core.ExecuteScriptAsync(
                "(()=>{const change=()=>document.querySelector('.language').click();" +
                "change();const ok=document.documentElement.lang==='en' && document.querySelector('#actions button').textContent==='Next';" +
                "change();return ok && document.documentElement.lang==='ko' && scene.id==='01' && document.querySelector('#actions button').textContent==='다음 단계'})()");
            if (bilingual != "true") throw new InvalidDataException("Language change failed");
            if (await core.ExecuteScriptAsync(ScoresAtZero) != "true")
                throw new InvalidDataException("Score changed after switching language");
            await Task.Delay(250);
            string next = await core.ExecuteScriptAsync("document.querySelector('#actions button').getBoundingClientRect().bottom");
            const int WS_CAPTION = 0x00C00000, WS_THICKFRAME = 0x00040000;
            const int GWL_STYLE = -16, WS_SYSMENU = 0x00080000, WS_MINIMIZEBOX = 0x00020000, WS_MAXIMIZEBOX = 0x00010000;
            int style = GetWindowStyle(Handle, GWL_STYLE);
            if (style == 0 || (style & (WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)) != 0 ||
                ControlBox || MaximizeBox || MinimizeBox || TopMost || !ShowInTaskbar || FormBorderStyle != FormBorderStyle.None ||
                Bounds != GuideBounds() || ClientSize != Size || browser.Bounds != ClientRectangle)
                throw new InvalidOperationException("Guide layout mismatch. Style " + style.ToString("X8") +
                    ", frame " + FormBorderStyle + ", bounds " + Bounds + ", target " + GuideBounds() +
                    ", client " + ClientRectangle + ", browser " + browser.Bounds + ", taskbar " + ShowInTaskbar);
            File.WriteAllText(Path.Combine(Launcher.Storage, "check.log"),
                "PASS | KO EN KO | GAME START bottom " + start + " | How to play | Scene 01 next bottom " + next +
                " | Native bridge (offline) | Score 0/100 | Questions 0/10" +
                " | [width,height,dpr,scenes] " + size + " | Sources " + sources.Count +
                " | Taskbar " + ShowInTaskbar + " | Icon " + Icon.Width + "x" + Icon.Height +
                " | Borderless | Client fills window | Fixed upper right " + Bounds + " | TopMost " + TopMost + " | ONECLICK");
            Environment.ExitCode = 0;
            Stop(null);
        }
        catch (Exception error) { Stop(error); }
    }

}
