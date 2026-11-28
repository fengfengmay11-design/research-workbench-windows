using System;
using System.IO;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Threading;

// Disposable WPF client, used only in Windows acceptance (no vendor credentials).
public static class NativeWindow {
    static T Id<T>(T node, string id) where T : FrameworkElement {
        AutomationProperties.SetAutomationId(node,id);
        return node;
    }
    [STAThread]
    public static void Main(string[] args) {
        var app = new Application();
        var root = new StackPanel();
        var window = new Window { Title=args[0], Width=680, Height=820, Content=root };
        var account = Id(new TextBlock {Text="synthetic-account"}, "account");
        var thread = Id(new TextBlock {Text=Guid.NewGuid().ToString()}, "thread");
        var rows = new StackPanel();
        var history = Id(new GroupBox {Header="Conversation",Content=rows},"history");
        var edit = Id(new TextBox {AcceptsReturn=true,Height=28},"editor");
        var send = Id(new Button {Content="Send"},"send");
        var external = Id(new Button {Content="Native conversation"},"external");
        var switchChat = Id(new Button {Content="Switch"},"switch");
        Action<string,string> add = (role,text) => {
            var content = new StackPanel();
            content.Children.Add(Id(new TextBlock {Text=text, Height=18}, "body"));
            if(role=="assistant") content.Children.Add(Id(new Button {Content="Copy"}, "complete"));
            rows.Children.Add(Id(new GroupBox {Header=role,Content=content},role));
        };
        send.Click += (s,e) => {
            string prompt=edit.Text.Replace("\r\n","\n");
            if(prompt.Length==0) return;
            edit.Text=""; add("user",prompt);
            File.AppendAllText(args[1], "send\n");
            var timer = new DispatcherTimer {Interval=TimeSpan.FromMilliseconds(prompt.Contains("slow-for-cancel") ? 9000 : 900)};
            timer.Tick += (o,ev) => {timer.Stop(); add("assistant","fixture reply "+File.ReadAllLines(args[1]).Length);};
            timer.Start();
        };
        external.Click += (s,e) => {add("user","external question");add("assistant","external answer");};
        switchChat.Click += (s,e) => {thread.Text=Guid.NewGuid().ToString();};
        foreach(var c in new FrameworkElement[]{account,thread,history,edit,send,external,switchChat}) root.Children.Add(c);
        app.Run(window);
    }
}

