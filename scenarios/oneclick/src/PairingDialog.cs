using System.Drawing;
using System.Windows.Forms;

// The single-use code never enters the WebView, its history or its autofill store.
internal sealed class PairingDialog : Form
{
    private readonly TextBox input = new TextBox();
    internal string Code { get { return input.Text; } }

    internal PairingDialog(bool english, bool reconnect)
    {
        string action = english ? (reconnect ? "Reconnect" : "Connect") : (reconnect ? "다시 연결" : "회차 연결");
        Text = "ONECLICK  |  " + action;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterParent;
        ShowInTaskbar = ShowIcon = MinimizeBox = MaximizeBox = false;
        BackColor = Color.FromArgb(10, 18, 34);
        ForeColor = Color.White;
        Font = new Font("Malgun Gothic", 10);
        AutoScaleDimensions = new SizeF(96, 96);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(336, 244);
        var prompt = new Label {
            Text = english ? "Enter your 12-character code" : "회차 연결 코드 12자 입력",
            Font = new Font(Font, FontStyle.Bold), Bounds = new Rectangle(18, 16, 300, 24)
        };
        var hint = new Label {
            Text = english ? "Get a code on the web. It lasts up to 2 minutes. Hyphens are optional."
                           : "웹에서 발급받은 코드는 최대 2분간 유효합니다. 하이픈은 생략해도 됩니다.",
            ForeColor = Color.FromArgb(192, 206, 229), Bounds = new Rectangle(18, 46, 300, 52)
        };
        if (reconnect)
            hint.Text = english ? "Use a new code for this session. Your answers will be kept."
                                : "같은 회차에서 발급받은 새 코드를 입력하세요. 선택한 답안은 유지됩니다.";
        input.AccessibleName = prompt.Text;
        input.AccessibleDescription = hint.Text;
        input.Bounds = new Rectangle(20, 104, 296, 34);
        input.Font = new Font("Consolas", 16);
        input.UseSystemPasswordChar = true;
        input.MaxLength = 64;
        var feedback = new Label {
            Bounds = new Rectangle(18, 141, 300, 30),
            ForeColor = Color.FromArgb(255, 207, 131)
        };
        var cancel = new Button {
            Text = english ? "Cancel" : "취소", DialogResult = DialogResult.Cancel,
            Bounds = new Rectangle(20, 184, 114, 38), FlatStyle = FlatStyle.Flat
        };
        var connect = new Button {
            Text = action, DialogResult = DialogResult.OK,
            BackColor = Color.FromArgb(133, 243, 213), ForeColor = BackColor,
            Bounds = new Rectangle(144, 184, 172, 38), FlatStyle = FlatStyle.Flat, Enabled = false
        };
        input.TextChanged += (s, e) => {
            connect.Enabled = AnswerClient.ValidCode(input.Text);
            feedback.Text = connect.Enabled || input.TextLength == 0 ? "" : english
                ? "12 letters or digits. No I, L, O or U."
                : "영문·숫자 12자 (I, L, O, U 제외)";
        };
        Controls.AddRange(new Control[] { prompt, hint, input, feedback, connect, cancel });
        AcceptButton = connect;
        CancelButton = cancel;
        ActiveControl = input;
    }
}
