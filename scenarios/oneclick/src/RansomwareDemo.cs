using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

// ONECLICK's standalone, offline stage prop. It reads only the supplied report.txt
// and transforms copies in memory. It never writes a file or changes Windows settings.
internal static class RansomwareDemoProgram
{
    [STAThread]
    private static void Main(string[] args)
    {
        byte[] report;
        try
        {
            report = LoadBundledReport();
            if (args.Length == 1 && args[0] == "--check")
            {
                var model = new DemoFiles(report);
                model.Lock();
                if (!model.IsLocked || model.Read("report.txt") != null)
                    throw new InvalidOperationException("Lock state failed.");
                foreach (string name in model.Names)
                {
                    byte[] locked = model.Bytes(name);
                    byte[] plain = model.OriginalBytes(name);
                    for (int i = 0; i < plain.Length; i++)
                        if (locked[i] != (byte)(plain[i] ^ 0xFF))
                            throw new InvalidOperationException("XOR 255 transformation failed.");
                }
                model.Restore();
                if (model.IsLocked || model.Read("report.txt") != Encoding.UTF8.GetString(report))
                    throw new InvalidOperationException("Restore state failed.");
                foreach (string name in model.Names)
                {
                    byte[] restored = model.Bytes(name);
                    byte[] plain = model.OriginalBytes(name);
                    if (restored.Length != plain.Length)
                        throw new InvalidOperationException("Restored document length changed.");
                    for (int i = 0; i < plain.Length; i++)
                        if (restored[i] != plain[i])
                            throw new InvalidOperationException("Restored document bytes differ.");
                }
                Environment.ExitCode = 0;
                return;
            }
            if (args.Length == 1 && args[0] == "--check-layout")
            {
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                using (var window = new DemoWindow(new DemoFiles(report)))
                {
                    foreach (Size size in new[] { new Size(660, 460), new Size(950, 620) })
                        if (!window.ButtonsFit(size))
                            throw new InvalidOperationException("A demo button is clipped.");
                }
                Environment.ExitCode = 0;
                return;
            }
            if (args.Length == 1 && args[0] == "--check-prop")
            {
                CheckDesktopProp(report);
                Environment.ExitCode = 0;
                return;
            }
            if (args.Length != 0)
                throw new ArgumentException("This demo does not accept a file path or other arguments.");
            CheckDesktopProp(report);
        }
        catch (Exception error)
        {
            if (args.Length == 1 && (args[0] == "--check" || args[0] == "--check-prop" || args[0] == "--check-layout"))
                Environment.ExitCode = 1;
            else
                MessageBox.Show(error.Message, "ONECLICK 체험 준비 확인", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new DemoWindow(new DemoFiles(report)));
    }

    private static byte[] LoadBundledReport()
    {
        using (Stream input = Assembly.GetExecutingAssembly().GetManifestResourceStream("OneClickReport"))
        {
            if (input == null || input.Length < 100 || input.Length > 65536)
                throw new InvalidOperationException("The bundled fictional report is unavailable.");
            using (var output = new MemoryStream())
            {
                input.CopyTo(output);
                return output.ToArray();
            }
        }
    }

    private static void CheckDesktopProp(byte[] expected)
    {
        string path = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "report.txt");
        if (!File.Exists(path) || (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidOperationException("RansomwareDemo.exe와 제공된 report.txt를 같은 바탕화면 폴더에 두세요.");
        using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
        {
            if (stream.Length != expected.Length)
                throw new InvalidOperationException("제공된 체험용 report.txt가 아닙니다. 파일은 수정하지 않았습니다.");
            byte[] actual = new byte[expected.Length];
            int offset = 0;
            while (offset < actual.Length)
            {
                int count = stream.Read(actual, offset, actual.Length - offset);
                if (count == 0) throw new EndOfStreamException("report.txt를 모두 읽지 못했습니다.");
                offset += count;
            }
            for (int i = 0; i < expected.Length; i++)
                if (actual[i] != expected[i])
                    throw new InvalidOperationException("제공된 체험용 report.txt가 아닙니다. 파일은 수정하지 않았습니다.");
        }
    }
}

internal sealed class DemoFiles
{
    private readonly Dictionary<string, byte[]> original = new Dictionary<string, byte[]>();
    private readonly Dictionary<string, byte[]> current = new Dictionary<string, byte[]>();
    internal readonly string[] Names = { "report.txt", "observations.csv", "review-notes.txt" };
    internal bool IsLocked { get; private set; }

    internal DemoFiles(byte[] report)
    {
        original.Add(Names[0], (byte[])report.Clone());
        original.Add(Names[1], Encoding.UTF8.GetBytes("time,call_count,note\n04:16,2,recorded\n04:17,,no reading\n04:18,3,recorded\n"));
        original.Add(Names[2], Encoding.UTF8.GetBytes("ONECLICK fictional review notes\nCheck the missing 04:17 reading.\n"));
        Restore();
    }

    internal void Lock()
    {
        if (IsLocked) return;
        foreach (string name in Names)
        {
            byte[] bytes = current[name];
            for (int i = 0; i < bytes.Length; i++) bytes[i] ^= 0xFF;
        }
        IsLocked = true;
    }

    internal void Restore()
    {
        foreach (string name in Names) current[name] = (byte[])original[name].Clone();
        IsLocked = false;
    }

    internal string Read(string name)
    {
        return IsLocked ? null : Encoding.UTF8.GetString(current[name]);
    }

    internal byte[] Bytes(string name) { return (byte[])current[name].Clone(); }
    internal byte[] OriginalBytes(string name) { return (byte[])original[name].Clone(); }

    internal string Preview(string name)
    {
        if (!IsLocked) return Read(name);
        var preview = new StringBuilder();
        byte[] bytes = current[name];
        for (int i = 0; i < Math.Min(bytes.Length, 96); i++)
        {
            if (i > 0) preview.Append(i % 16 == 0 ? Environment.NewLine : " ");
            preview.Append(bytes[i].ToString("X2"));
        }
        return preview.ToString();
    }
}

internal sealed class DemoWindow : Form
{
    private readonly DemoFiles files;
    private readonly ListBox names = new ListBox();
    private readonly TextBox preview = new TextBox();
    private readonly Label status = new Label();
    private readonly Button start = new Button();
    private readonly Button restore = new Button();
    private readonly Button minimize = new Button();
    private readonly FlowLayoutPanel buttons = new FlowLayoutPanel();
    private readonly TableLayoutPanel layout = new TableLayoutPanel();

    internal DemoWindow(DemoFiles files)
    {
        this.files = files;
        Text = "ONECLICK | 파일 잠금 모의 체험";
        Size = new Size(950, 620);
        MinimumSize = new Size(660, 460);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(7, 18, 30);
        ForeColor = Color.White;
        Font = new Font("Segoe UI", 11F);
        FormClosing += delegate { files.Restore(); };

        layout.Dock = DockStyle.Fill;
        layout.Padding = new Padding(24);
        layout.ColumnCount = 2;
        layout.RowCount = 4;
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 240));
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 64));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 68));
        layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 65));
        Controls.Add(layout);

        var title = new Label();
        title.Text = "ONECLICK  /  가상 파일 잠금";
        title.Font = new Font("Segoe UI", 24F, FontStyle.Bold);
        title.ForeColor = Color.FromArgb(255, 160, 155);
        title.Dock = DockStyle.Fill;
        title.TextAlign = ContentAlignment.MiddleLeft;
        layout.Controls.Add(title, 0, 0);
        layout.SetColumnSpan(title, 2);

        status.Dock = DockStyle.Fill;
        status.TextAlign = ContentAlignment.MiddleLeft;
        status.Text = "체험용 문서를 확인했습니다. 잠금은 이 창 안에서만 연출합니다.";
        layout.Controls.Add(status, 0, 1);
        layout.SetColumnSpan(status, 2);

        names.Dock = DockStyle.Fill;
        names.BackColor = Color.FromArgb(16, 35, 53);
        names.ForeColor = Color.White;
        names.BorderStyle = BorderStyle.None;
        names.Font = new Font("Consolas", 12F);
        names.Items.AddRange(files.Names);
        names.SelectedIndexChanged += delegate { UpdatePreview(); };
        layout.Controls.Add(names, 0, 2);

        preview.Multiline = true;
        preview.ReadOnly = true;
        preview.ScrollBars = ScrollBars.Vertical;
        preview.Dock = DockStyle.Fill;
        preview.BackColor = Color.FromArgb(12, 25, 39);
        preview.ForeColor = Color.White;
        preview.Font = new Font("Consolas", 11F);
        layout.Controls.Add(preview, 1, 2);

        buttons.Dock = DockStyle.Fill;
        buttons.WrapContents = false;
        layout.Controls.Add(buttons, 0, 3);
        layout.SetColumnSpan(buttons, 2);
        start.Text = "가상 잠금 시작\r\nStart fictional lock";
        start.Font = new Font("Segoe UI", 9F);
        start.Width = 170;
        start.Height = 48;
        start.Click += delegate
        {
            files.Lock();
            WindowState = FormWindowState.Maximized;
            BackColor = Color.Black;
            layout.BackColor = Color.Black;
            status.Text = "가상 문서 3개 잠김 · XOR 255 (메모리). 실제 report.txt와 Windows 배경은 그대로입니다.";
            start.Enabled = false;
            restore.Enabled = true;
            UpdatePreview();
        };
        buttons.Controls.Add(start);

        restore.Text = "복구하고 닫기\r\nRestore and close";
        restore.Font = new Font("Segoe UI", 9F);
        restore.Width = 170;
        restore.Height = 48;
        restore.Enabled = false;
        restore.Click += delegate { Close(); };
        buttons.Controls.Add(restore);

        minimize.Text = "안내 창으로 돌아가기\r\nReturn to guide";
        minimize.Font = new Font("Segoe UI", 9F);
        minimize.Width = 180;
        minimize.Height = 48;
        minimize.Click += delegate { WindowState = FormWindowState.Minimized; };
        buttons.Controls.Add(minimize);

        names.SelectedIndex = 0;
    }

    internal bool ButtonsFit(Size size)
    {
        Size = size;
        CreateControl();
        PerformLayout();
        layout.PerformLayout();
        buttons.PerformLayout();
        Rectangle visible = buttons.ClientRectangle;
        if (visible.Width < 300 || visible.Height < 48) return false;
        foreach (Control button in buttons.Controls)
        {
            if (button.Width == 0 || button.Height == 0 || !visible.Contains(button.Bounds)) return false;
            string[] lines = button.Text.Split(new[] { "\r\n" }, StringSplitOptions.None);
            if (lines.Length * TextRenderer.MeasureText("Hg", button.Font).Height > button.ClientSize.Height - 4)
                return false;
            foreach (string line in lines)
                if (TextRenderer.MeasureText(line, button.Font).Width > button.ClientSize.Width - 8)
                    return false;
        }
        return true;
    }

    private void UpdatePreview()
    {
        if (names.SelectedItem == null) return;
        string name = (string)names.SelectedItem;
        preview.Text = files.IsLocked
            ? name + "  /  잠김 (가상)" + Environment.NewLine + Environment.NewLine + files.Preview(name)
            : name + "  /  원본 (가상)" + Environment.NewLine + Environment.NewLine + files.Preview(name);
    }
}
