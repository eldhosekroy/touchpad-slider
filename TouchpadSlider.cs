// TouchpadSlider: slide one finger along a Precision touchpad edge.
// Right edge = volume, left edge = brightness, bottom edge = position in the playing video or audio.
//
// Build (PowerShell):
//   $fw = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319"; $wm = "$env:WINDIR\System32\WinMetadata"
//   & "$fw\csc.exe" /target:winexe /platform:x64 /out:TouchpadSlider.exe /win32icon:Logo\logo.ico /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Management.dll "/r:$wm\Windows.Foundation.winmd" "/r:$wm\Windows.Media.winmd" "/r:$fw\System.Runtime.dll" "/r:$fw\System.Runtime.WindowsRuntime.dll" TouchpadSlider.cs
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Management;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;
using Windows.Media.Control;

static class Settings
{
    public const double EdgeWidth = 0.08;     // left and right strips, as a fraction of touchpad width
    public const double BottomHeight = 0.10;  // bottom strip, as a fraction of touchpad height
    public const double StartMove = 0.018;    // side travel needed before a slide takes over
    public const double BottomStart = 0.03;   // the same for the bottom, where pointer moves often start
    public const double Slack = 0.004;        // ignores finger wobble, including the roll as it lifts
    public const double LevelRange = 110;     // volume or brightness percent for a full-height slide
    public const double SeekRange = 200;      // video or audio seconds for a full-width slide at normal speed
    public const double SlowGain = 0.5;       // slow bottom slides move less, for fine control
    public const double FastGain = 1.5;       // quick bottom slides move more
}

enum Edge { Right, Left, Bottom }

struct Contact { public int Id; public double X, Y; }

// Decides what the fingers are doing. Positions are fractions 0..1, with y = 0 at the top.
class Gesture
{
    enum State { Idle, Pending, Active, Ignored }
    State state = State.Idle;
    Edge edge;
    int id;
    double startX, startY, last, lastMs, speed;
    readonly Action<Edge, double> move;   // distance as a fraction of the pad; positive = up or right
    readonly Action<Edge> begin;
    readonly Action touch, end;           // touch = a finger landed on an edge and might start a slide

    public Gesture(Action<Edge, double> move, Action touch, Action<Edge> begin, Action end)
    {
        this.move = move; this.touch = touch; this.begin = begin; this.end = end;
    }

    public bool IsActive { get { return state == State.Active; } }

    public void Reset()
    {
        if (state == State.Active) end();
        state = State.Idle;
    }

    // Stay out of it until every finger lifts.
    public void Ignore() { Reset(); state = State.Ignored; }

    // One touchpad report: every finger now on the pad (palms left out), and whether the pad is clicked down.
    public void Frame(List<Contact> fingers, bool clicked, double ms)
    {
        if (fingers.Count == 0) { Reset(); return; }
        if (clicked) { Ignore(); return; }
        if (state == State.Active)
        {
            // Follow the sliding finger even if another one brushes the pad.
            foreach (Contact c in fingers) if (c.Id == id) { Touch(c, ms); return; }
            Ignore();
            return;
        }
        if (fingers.Count > 1) { Ignore(); return; }   // scrolling or pinching
        Touch(fingers[0], ms);
    }

    void Touch(Contact c, double ms)
    {
        if (state == State.Pending && c.Id != id) Reset();
        switch (state)
        {
            case State.Idle:
                id = c.Id; startX = c.X; startY = c.Y;
                state = OnSide || OnBottom ? State.Pending : State.Ignored;
                if (state == State.Pending) touch();
                break;
            case State.Pending:
                double dx = Math.Abs(c.X - startX) * 1.7;   // pads are roughly 1.7x wider than tall
                double dy = Math.Abs(c.Y - startY);
                if (OnSide && dy >= Settings.StartMove && dy > dx)
                    Begin(startX <= Settings.EdgeWidth ? Edge.Left : Edge.Right, startY - c.Y, Settings.StartMove, c, ms);
                else if (OnBottom && dx >= Settings.BottomStart && dx > 2 * dy)
                    Begin(Edge.Bottom, c.X - startX, Settings.BottomStart / 1.7, c, ms);
                else if (Math.Max(dx, dy) >= Settings.BottomStart) state = State.Ignored;
                break;
            case State.Active:
                Follow(c, ms);
                break;
        }
    }

    void Follow(Contact c, double ms)
    {
        // The slide trails the finger by a hair, so tiny wobbles do nothing.
        double now = Along(c), moved = 0;
        if (now > last + Settings.Slack) moved = now - Settings.Slack - last;
        else if (now < last - Settings.Slack) moved = now + Settings.Slack - last;
        last += moved;
        double dt = Math.Max(1, ms - lastMs);
        lastMs = ms;
        speed = 0.7 * speed + 0.3 * Math.Abs(moved) / dt * 1000;   // pad lengths per second
        if (moved == 0) return;
        // Volume and brightness match the finger exactly. Only skipping speeds up, since videos can be long.
        if (edge == Edge.Bottom)
            moved *= Settings.SlowGain + Math.Max(0, Math.Min(1, (speed - 0.25) / 1.25)) * (Settings.FastGain - Settings.SlowGain);
        move(edge, moved);
    }

    bool OnSide { get { return startX <= Settings.EdgeWidth || startX >= 1 - Settings.EdgeWidth; } }
    bool OnBottom { get { return startY >= 1 - Settings.BottomHeight; } }
    double Along(Contact c) { return edge == Edge.Bottom ? c.X : 1 - c.Y; }

    void Begin(Edge e, double direction, double used, Contact c, double ms)
    {
        edge = e; state = State.Active;
        last = (e == Edge.Bottom ? startX : 1 - startY) + Math.Sign(direction) * used;
        lastMs = ms; speed = 0.5;
        begin(e);
        Follow(c, ms);   // count whatever the finger moved past the starting distance
    }
}

// Moves the position of whatever is playing, through the media controls built into Windows.
static class Playback
{
    static readonly object gate = new object();
    static readonly AutoResetEvent wake = new AutoResetEvent(false);
    static double pending;
    static bool fresh = true;
    static Thread worker;
    public static Action<Seek> Changed;   // called on the worker thread

    public class Seek { public bool Back; public string Problem; public double Position, Length; }

    // Call at the start of each slide, then Change as it moves.
    public static void Begin() { Post(0, true); }
    public static void Change(double seconds) { Post(seconds, false); }

    static void Post(double seconds, bool begin)
    {
        lock (gate)
        {
            pending += seconds; fresh |= begin;
            if (worker == null)
            {
                worker = new Thread(Work);
                worker.IsBackground = true;
                worker.Start();
            }
        }
        wake.Set();
    }

    static void Work()
    {
        Target target = null;
        bool unsent = false;
        System.Diagnostics.Stopwatch sent = System.Diagnostics.Stopwatch.StartNew();
        while (true)
        {
            if (unsent) wake.WaitOne((int)Math.Max(0, 100 - sent.ElapsedMilliseconds)); else wake.WaitOne();
            double seconds; bool begin;
            lock (gate) { seconds = pending; begin = fresh; pending = 0; fresh = false; }
            Seek show = new Seek();
            show.Back = seconds < 0;
            try
            {
                // Right after a skip the player may still report its old position, so keep our own.
                if (begin && (target == null || sent.ElapsedMilliseconds > 1500))
                {
                    target = Target.Find();
                    if (target == null) show.Problem = "Nothing is playing";
                    else if (!target.CanSeek) { show.Problem = "Can't skip in this player"; target = null; }
                }
                if (target != null)
                {
                    if (seconds != 0) { target.Nudge(seconds); unsent = true; }
                    show.Position = target.Position; show.Length = target.Length;
                }
                if (Changed != null && (begin || (target != null && seconds != 0))) Changed(show);
                if (unsent && sent.ElapsedMilliseconds >= 100)   // do not flood the player
                {
                    unsent = false;
                    sent.Restart();
                    if (!target.Send()) throw new InvalidOperationException();
                }
            }
            catch (Exception)
            {
                target = null; unsent = false;
                show.Problem = "Can't skip in this player";
                if (Changed != null) Changed(show);
            }
        }
    }

    public class Target
    {
        GlobalSystemMediaTransportControlsSession session;
        double position, start, end, rate;
        DateTimeOffset at;
        public double Position { get { return position - start; } }
        public double Length { get { return end - start; } }
        public bool CanSeek { get { return end > start && session.GetPlaybackInfo().Controls.IsPlaybackPositionEnabled; } }

        // Prefers something that is playing; otherwise uses the player Windows considers current.
        public static Target Find()
        {
            GlobalSystemMediaTransportControlsSessionManager manager = Wait(GlobalSystemMediaTransportControlsSessionManager.RequestAsync());
            GlobalSystemMediaTransportControlsSession pick = manager.GetCurrentSession();
            if (pick == null || !Playing(pick))
                foreach (GlobalSystemMediaTransportControlsSession s in manager.GetSessions())
                    if (Playing(s)) { pick = s; break; }
            if (pick == null) return null;

            GlobalSystemMediaTransportControlsSessionTimelineProperties line = pick.GetTimelineProperties();
            double? speed = pick.GetPlaybackInfo().PlaybackRate;
            Target t = new Target();
            t.session = pick;
            t.start = line.StartTime.TotalSeconds; t.end = line.EndTime.TotalSeconds;
            t.rate = Playing(pick) ? (speed ?? 1) : 0;
            t.position = line.Position.TotalSeconds;
            t.at = line.LastUpdatedTime;   // players report rarely, so work out where it is now
            t.CatchUp();
            return t;
        }

        static bool Playing(GlobalSystemMediaTransportControlsSession s)
        {
            return s.GetPlaybackInfo().PlaybackStatus == GlobalSystemMediaTransportControlsSessionPlaybackStatus.Playing;
        }

        void CatchUp()
        {
            DateTimeOffset now = DateTimeOffset.Now;
            double gone = (now - at).TotalSeconds;
            if (gone > 0 && gone < 86400) position += gone * rate;
            at = now;
            position = Math.Max(start, Math.Min(end, position));
        }

        public void Nudge(double seconds)
        {
            CatchUp();
            position = Math.Max(start, Math.Min(Math.Max(start, end - 1), position + seconds));   // stop just short of the end
        }

        public bool Send()
        {
            CatchUp();
            return Wait(session.TryChangePlaybackPositionAsync(TimeSpan.FromSeconds(position).Ticks));
        }

        static T Wait<T>(Windows.Foundation.IAsyncOperation<T> op)
        {
            for (int i = 0; i < 300 && op.Status == Windows.Foundation.AsyncStatus.Started; i++) Thread.Sleep(10);
            return op.GetResults();
        }
    }
}

// A 0-100 level that follows the finger. Works on its own thread, so a slow device never delays the touchpad.
class Level
{
    readonly object gate = new object();
    readonly AutoResetEvent wake = new AutoResetEvent(false);
    readonly Func<int> read;
    readonly Action<int, bool> write;     // (new level, going up?)
    double pending;
    bool fresh = true;
    Thread worker;
    public Action<int> Changed;           // called on the worker thread

    public Level(Func<int> read, Action<int, bool> write) { this.read = read; this.write = write; }

    // Call at the start of each slide, then Change as it moves.
    public void Begin() { Post(0, true); }
    public void Change(double percent) { Post(percent, false); }

    void Post(double percent, bool begin)
    {
        lock (gate)
        {
            pending += percent; fresh |= begin;
            if (worker == null)
            {
                worker = new Thread(Work);
                worker.IsBackground = true;
                worker.Start();
            }
        }
        wake.Set();
    }

    void Work()
    {
        double exact = 0;
        int level = 0;
        bool known = false;
        while (true)
        {
            wake.WaitOne();
            double delta; bool begin;
            lock (gate) { delta = pending; begin = fresh; pending = 0; fresh = false; }
            try
            {
                if (begin || !known) { level = read(); exact = level; known = true; }   // something else may have changed it
                exact = Math.Max(0, Math.Min(100, exact + delta));
                int target = (int)Math.Round(exact);
                bool changed = target != level;
                if (changed) write(target, target > level);
                level = target;
                if (Changed != null && (begin || changed)) Changed(level);
            }
            catch (Exception) { known = false; }   // e.g. lid closed, only an external monitor, or no speakers
        }
    }
}

// The built-in screen's brightness.
static class Brightness
{
    public static readonly Level Slider = new Level(Get, delegate(int percent, bool up) { Set(percent); });
    [ThreadStatic] static ManagementObject control;   // finding it is slower than using it, so keep it

    public static int Get()
    {
        using (ManagementObjectSearcher s = new ManagementObjectSearcher("root\\wmi", "SELECT CurrentBrightness FROM WmiMonitorBrightness WHERE Active=TRUE"))
            foreach (ManagementObject o in s.Get())
                using (o) return Convert.ToInt32(o["CurrentBrightness"]);
        throw new InvalidOperationException("No adjustable screen.");
    }

    public static void Set(int percent)
    {
        for (int attempt = 0; ; attempt++)
        {
            try
            {
                if (control == null)
                    using (ManagementObjectSearcher s = new ManagementObjectSearcher("root\\wmi", "SELECT * FROM WmiMonitorBrightnessMethods WHERE Active=TRUE"))
                        foreach (ManagementObject o in s.Get()) control = o;
                if (control == null) throw new InvalidOperationException("No adjustable screen.");
                control.InvokeMethod("WmiSetBrightness", new object[] { (uint)0, (byte)percent });
                return;
            }
            catch (ManagementException) { control = null; if (attempt > 0) throw; }   // the screen changed: look again once
        }
    }
}

// The volume of the current default speakers or headphones.
static class Volume
{
    public static readonly Level Slider = new Level(Get, delegate(int percent, bool up)
    {
        Set(percent);
        if (up) Marshal.ThrowExceptionForHR(speakers.SetMute(0, IntPtr.Zero));   // turning it up unmutes, like the volume keys
    });
    [ThreadStatic] static IAudioEndpointVolume speakers;

    public static int Get()
    {
        IMMDeviceEnumerator devices = (IMMDeviceEnumerator)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")));
        IMMDevice device;
        Marshal.ThrowExceptionForHR(devices.GetDefaultAudioEndpoint(0, 1, out device));
        Guid id = typeof(IAudioEndpointVolume).GUID;
        object found;
        Marshal.ThrowExceptionForHR(device.Activate(ref id, 23, IntPtr.Zero, out found));
        speakers = (IAudioEndpointVolume)found;
        float level;
        Marshal.ThrowExceptionForHR(speakers.GetMasterVolumeLevelScalar(out level));
        return (int)Math.Round(level * 100);
    }

    // Uses the device found by the last Get on this thread.
    public static void Set(int percent)
    {
        if (speakers == null) Get();
        Marshal.ThrowExceptionForHR(speakers.SetMasterVolumeLevelScalar(percent / 100f, IntPtr.Zero));
    }
}

[ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator
{
    void Unused1();
    [PreserveSig] int GetDefaultAudioEndpoint(int flow, int role, out IMMDevice device);
}

[ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice { [PreserveSig] int Activate(ref Guid id, int context, IntPtr options, [MarshalAs(UnmanagedType.IUnknown)] out object result); }

// Only the methods used here are described properly; the rest hold their place in the list.
[ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioEndpointVolume
{
    void Unused1(); void Unused2(); void Unused3(); void Unused4();
    [PreserveSig] int SetMasterVolumeLevelScalar(float level, IntPtr context);
    void Unused5();
    [PreserveSig] int GetMasterVolumeLevelScalar(out float level);
    void Unused6(); void Unused7(); void Unused8(); void Unused9();
    [PreserveSig] int SetMute(int mute, IntPtr context);
}

[ComImport, Guid("6d5140c1-7436-11ce-8034-00aa006009fa"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IServiceProviderCom { [PreserveSig] int QueryService(ref Guid service, ref Guid iid, out IntPtr result); }

// Opens Windows' own volume or brightness pop-up. Undocumented, so a Windows update could stop it working.
static class SystemPopup
{
    public const int VolumeType = 0, BrightnessType = 3;
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate int ShowFn(IntPtr self, int type, uint monitor);
    static IntPtr popup;

    public static bool Show(int type)
    {
        for (int attempt = 0; attempt < 2; attempt++)
        {
            try
            {
                if (popup == IntPtr.Zero && !Connect()) return false;
                IntPtr method = Marshal.ReadIntPtr(Marshal.ReadIntPtr(popup), 3 * IntPtr.Size);
                ShowFn show = (ShowFn)Marshal.GetDelegateForFunctionPointer(method, typeof(ShowFn));
                if (show(popup, type, 0) >= 0) return true;
            }
            catch (COMException) { }
            if (popup != IntPtr.Zero) { Marshal.Release(popup); popup = IntPtr.Zero; }   // Explorer restarted: reconnect once
        }
        return false;
    }

    static bool Connect()
    {
        object shell = Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("C2F03A33-21F5-47FA-B4BB-156362A2F239")));
        try
        {
            Guid id = new Guid("41f9d2fb-7834-4ab6-8b1b-73e74064b465");
            IServiceProviderCom services = shell as IServiceProviderCom;
            return services != null && services.QueryService(ref id, ref id, out popup) >= 0 && popup != IntPtr.Zero;
        }
        finally { Marshal.ReleaseComObject(shell); }
    }
}

// Playback bar, and a backup for volume and brightness if Windows' own pop-up is unavailable. Never takes focus and lets clicks pass through.
class Indicator : Form
{
    readonly System.Windows.Forms.Timer hide = new System.Windows.Forms.Timer();
    readonly float scale;
    readonly bool light;
    enum Symbol { None, Sun, Forward, Back }
    Symbol symbol;
    double fraction;
    string text = "";

    public Indicator()
    {
        using (Graphics g = Graphics.FromHwnd(IntPtr.Zero)) scale = g.DpiX / 96f;
        object theme = Microsoft.Win32.Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "SystemUsesLightTheme", 0);
        light = theme is int && (int)theme == 1;
        AutoScaleMode = AutoScaleMode.None;
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        ShowInTaskbar = false;
        DoubleBuffered = true;
        Opacity = 0.97;
        BackColor = light ? Color.FromArgb(243, 243, 243) : Color.FromArgb(44, 44, 44);
        Height = (int)(46 * scale);
        hide.Interval = 1500;
        hide.Tick += delegate { hide.Stop(); Hide(); };
        int round = 2;
        Native.DwmSetWindowAttribute(Handle, 33, ref round, 4);   // Windows 11 rounded corners
    }

    protected override bool ShowWithoutActivation { get { return true; } }

    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams cp = base.CreateParams;
            cp.ExStyle |= 0x08000000 | 0x80000 | 0x80 | 0x20 | 0x8;   // no-activate, layered, tool window, click-through, topmost
            return cp;
        }
    }

    public void ShowBrightness(int value)
    {
        if (!SystemPopup.Show(SystemPopup.BrightnessType)) ShowLevel(value);
    }

    public void ShowVolume(int value)
    {
        if (!SystemPopup.Show(SystemPopup.VolumeType)) Display(210, Symbol.None, 0, "Volume " + value);
    }

    // Shows each change on the window's own thread.
    public void Connect()
    {
        Volume.Slider.Changed = delegate(int v) { BeginInvoke(new Action<int>(ShowVolume), v); };
        Brightness.Slider.Changed = delegate(int v) { BeginInvoke(new Action<int>(ShowBrightness), v); };
        Playback.Changed = delegate(Playback.Seek v) { BeginInvoke(new Action<Playback.Seek>(ShowSeek), v); };
    }

    void ShowLevel(int value) { Display(200, Symbol.Sun, value / 100.0, value.ToString()); }

    public void ShowSeek(Playback.Seek s)
    {
        if (s.Problem != null) Display(210, Symbol.None, 0, s.Problem);
        else Display(300, s.Back ? Symbol.Back : Symbol.Forward, s.Position / s.Length, Clock(s.Position) + " / " + Clock(s.Length));
    }

    static string Clock(double seconds)
    {
        TimeSpan t = TimeSpan.FromSeconds(Math.Max(0, seconds));
        return t.TotalHours >= 1 ? string.Format("{0}:{1:00}:{2:00}", (int)t.TotalHours, t.Minutes, t.Seconds) : string.Format("{0}:{1:00}", t.Minutes, t.Seconds);
    }

    void Display(int width, Symbol icon, double part, string label)
    {
        symbol = icon; fraction = Math.Max(0, Math.Min(1, part)); text = label;
        Rectangle area = Screen.PrimaryScreen.WorkingArea;
        int w = (int)(width * scale), h = (int)(46 * scale);
        Bounds = new Rectangle(area.Left + (area.Width - w) / 2, area.Bottom - h - (int)(12 * scale), w, h);
        if (!Visible) Show();
        Invalidate();
        Update();
        hide.Stop(); hide.Start();
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
        Color ink = light ? Color.FromArgb(27, 27, 27) : Color.White;
        float mid = Height / 2f, cx = 23 * scale;
        if (symbol == Symbol.Sun)
            using (Pen pen = new Pen(ink, 1.5f * scale))
            {
                pen.StartCap = pen.EndCap = LineCap.Round;
                float r = 3.5f * scale;
                g.DrawEllipse(pen, cx - r, mid - r, 2 * r, 2 * r);
                for (int i = 0; i < 8; i++)
                {
                    float c = (float)Math.Cos(i * Math.PI / 4), n = (float)Math.Sin(i * Math.PI / 4);
                    g.DrawLine(pen, cx + c * 6.3f * scale, mid + n * 6.3f * scale, cx + c * 8 * scale, mid + n * 8 * scale);
                }
            }
        else if (symbol != Symbol.None)
            using (Brush brush = new SolidBrush(ink))
            {
                float d = (symbol == Symbol.Back ? -1 : 1) * scale;   // two arrowheads pointing the way it moves
                for (int i = 0; i < 2; i++)
                {
                    float tail = cx + (i == 0 ? -7 : 0) * d;
                    g.FillPolygon(brush, new[] { new PointF(tail, mid - 5 * scale), new PointF(tail + 7 * d, mid), new PointF(tail, mid + 5 * scale) });
                }
            }
        float labelLeft = 0;
        if (symbol != Symbol.None)
        {
            float x0 = 44 * scale, x1 = 152 * scale;
            labelLeft = 158 * scale;
            Bar(g, Color.FromArgb(light ? 110 : 130, ink), x0, x1, mid);
            if (fraction > 0) Bar(g, SystemInformation.HighContrast ? SystemColors.Highlight : (light ? Color.FromArgb(0, 95, 184) : Color.FromArgb(96, 205, 255)), x0, x0 + (x1 - x0) * (float)fraction, mid);
        }
        using (Font font = new Font("Segoe UI", 14 * scale, GraphicsUnit.Pixel))
        using (Brush brush = new SolidBrush(ink))
        using (StringFormat centre = new StringFormat(StringFormatFlags.NoWrap))
        {
            centre.Alignment = centre.LineAlignment = StringAlignment.Center;
            g.DrawString(text, font, brush, new RectangleF(labelLeft, 0, Width - labelLeft - (labelLeft > 0 ? 6 * scale : 0), Height), centre);
        }
    }

    void Bar(Graphics g, Color color, float from, float to, float y)
    {
        using (Pen pen = new Pen(color, 4 * scale))
        {
            pen.StartCap = pen.EndCap = LineCap.Round;
            g.DrawLine(pen, from, y, to, y);
        }
    }
}

class Finger { public ushort Link; public int MinX, MaxX, MinY, MaxY; public bool HasX, HasY, HasId; }

class Pad { public IntPtr Preparsed; public List<Finger> Fingers = new List<Finger>(); public ushort CountLink; public bool HasConfidence; }

class TouchWindow : NativeWindow
{
    const int WM_INPUT = 0x00FF;
    readonly Dictionary<IntPtr, Pad> pads = new Dictionary<IntPtr, Pad>();
    readonly System.Windows.Forms.Timer watchdog = new System.Windows.Forms.Timer();
    readonly Gesture gesture;
    Native.POINT held;
    int lastReport;
    readonly System.Diagnostics.Stopwatch clock = System.Diagnostics.Stopwatch.StartNew();

    public TouchWindow()
    {
        gesture = new Gesture(Move, delegate { Native.GetCursorPos(out held); }, Begin, Release);
        CreateParams cp = new CreateParams();
        cp.Parent = new IntPtr(-3);   // message-only window
        CreateHandle(cp);
        Native.RAWINPUTDEVICE d = new Native.RAWINPUTDEVICE();
        d.UsagePage = 0x0D; d.Usage = 0x05; d.Flags = 0x100; d.Target = Handle;   // touchpad, also in background
        if (!Native.RegisterRawInputDevices(new[] { d }, 1, (uint)Marshal.SizeOf(d)))
            throw new System.ComponentModel.Win32Exception();
        watchdog.Interval = 150;
        watchdog.Tick += delegate { if (gesture.IsActive && Environment.TickCount - lastReport > 1000) gesture.Reset(); };
        watchdog.Start();
    }

    public void Stop() { watchdog.Stop(); gesture.Reset(); DestroyHandle(); }

    static void Move(Edge edge, double distance)
    {
        if (edge == Edge.Left) Brightness.Slider.Change(distance * Settings.LevelRange);
        else if (edge == Edge.Right) Volume.Slider.Change(distance * Settings.LevelRange);
        else Playback.Change(distance * Settings.SeekRange);
    }

    // Holds the pointer where it was when the finger landed, and shows the current level right away.
    void Begin(Edge edge)
    {
        Pin();
        if (edge == Edge.Left) Brightness.Slider.Begin();
        else if (edge == Edge.Right) Volume.Slider.Begin();
        else Playback.Begin();
    }

    void Pin()
    {
        Native.RECT r; r.L = held.X; r.T = held.Y; r.R = held.X + 1; r.B = held.Y + 1;
        Native.ClipCursor(ref r);
    }
    void Release() { Native.ClipCursorOff(IntPtr.Zero); }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == WM_INPUT) Read(m.LParam);
        base.WndProc(ref m);
    }

    void Read(IntPtr handle)
    {
        uint header = (uint)(8 + 2 * IntPtr.Size), size = 0;
        Native.GetRawInputData(handle, 0x10000003, IntPtr.Zero, ref size, header);
        if (size == 0) return;
        IntPtr buf = Marshal.AllocHGlobal((int)size);
        try
        {
            if (Native.GetRawInputData(handle, 0x10000003, buf, ref size, header) != size) return;
            if (Marshal.ReadInt32(buf) != 2) return;
            IntPtr device = Marshal.ReadIntPtr(buf, 8);
            Pad pad;
            if (!pads.TryGetValue(device, out pad)) { pad = OpenPad(device); pads[device] = pad; }
            if (pad == null) return;
            int len = Marshal.ReadInt32(buf, (int)header), count = Marshal.ReadInt32(buf, (int)header + 4);
            for (int i = 0; i < count; i++)
            {
                byte[] report = new byte[len];
                Marshal.Copy(new IntPtr(buf.ToInt64() + header + 8 + (long)i * len), report, 0, len);
                Report(pad, report);
            }
        }
        finally { Marshal.FreeHGlobal(buf); }
    }

    void Report(Pad pad, byte[] report)
    {
        int now = Environment.TickCount;
        if (now - lastReport > 500 && !gesture.IsActive) gesture.Reset();   // in case a finger lift was missed
        lastReport = now;

        uint contacts;
        if (!Value(pad, report, 0x0D, pad.CountLink, 0x54, out contacts) || contacts == 0) return;
        if (contacts > pad.Fingers.Count) { gesture.Ignore(); return; }   // more fingers than fit in one report

        List<Contact> fingers = new List<Contact>();
        foreach (Finger f in pad.Fingers)
        {
            ushort[] on = Pressed(pad, report, 0x0D, f.Link);
            if (Array.IndexOf(on, (ushort)0x47) >= 0) pad.HasConfidence = true;
            else if (pad.HasConfidence) continue;                 // the touchpad says this is a palm
            if (Array.IndexOf(on, (ushort)0x42) < 0) continue;    // not touching
            uint id, x, y;
            if (!Value(pad, report, 0x0D, f.Link, 0x51, out id) || !Value(pad, report, 1, f.Link, 0x30, out x)
                || !Value(pad, report, 1, f.Link, 0x31, out y)) continue;
            Contact c = new Contact();
            c.Id = (int)id;
            c.X = ((double)x - f.MinX) / (f.MaxX - f.MinX);
            c.Y = ((double)y - f.MinY) / (f.MaxY - f.MinY);
            fingers.Add(c);
        }
        gesture.Frame(fingers, Pressed(pad, report, 0x09, 0).Length > 0, clock.Elapsed.TotalMilliseconds);
        if (gesture.IsActive) Pin();
    }

    static bool Value(Pad pad, byte[] report, ushort page, ushort link, ushort usage, out uint value)
    {
        return Native.HidP_GetUsageValue(0, page, link, usage, out value, pad.Preparsed, report, (uint)report.Length) == Native.OK;
    }

    // Which on/off flags are set: finger down, finger is not a palm, or the click button.
    static ushort[] Pressed(Pad pad, byte[] report, ushort page, ushort link)
    {
        ushort[] usages = new ushort[16]; uint n = 16;
        if (Native.HidP_GetUsages(0, page, link, usages, ref n, pad.Preparsed, report, (uint)report.Length) != Native.OK) n = 0;
        Array.Resize(ref usages, (int)n);
        return usages;
    }

    public static Pad OpenPad(IntPtr device)
    {
        uint size = 0;
        Native.GetRawInputDeviceInfo(device, 0x20000005, IntPtr.Zero, ref size);
        if (size == 0) return null;
        Pad pad = new Pad();
        pad.Preparsed = Marshal.AllocHGlobal((int)size);   // kept for the life of the program
        Native.GetRawInputDeviceInfo(device, 0x20000005, pad.Preparsed, ref size);
        ushort[] caps = new ushort[32];
        if (Native.HidP_GetCaps(pad.Preparsed, caps) != Native.OK || caps[1] != 0x0D || caps[0] != 0x05) return null;
        ushort n = caps[24];
        Native.VALUECAPS[] values = new Native.VALUECAPS[n];
        if (Native.HidP_GetValueCaps(0, values, ref n, pad.Preparsed) != Native.OK) return null;
        SortedDictionary<ushort, Finger> found = new SortedDictionary<ushort, Finger>();
        for (int i = 0; i < n; i++)
        {
            Native.VALUECAPS v = values[i];
            if (v.UsagePage == 0x0D && v.Usage == 0x54) { pad.CountLink = v.Link; continue; }
            Finger f;
            if (!found.TryGetValue(v.Link, out f)) { f = new Finger(); f.Link = v.Link; found[v.Link] = f; }
            if (v.UsagePage == 1 && v.Usage == 0x30) { f.MinX = v.Min; f.MaxX = v.Max; f.HasX = v.Max > v.Min; }
            if (v.UsagePage == 1 && v.Usage == 0x31) { f.MinY = v.Min; f.MaxY = v.Max; f.HasY = v.Max > v.Min; }
            if (v.UsagePage == 0x0D && v.Usage == 0x51) f.HasId = true;
        }
        foreach (Finger f in found.Values) if (f.HasX && f.HasY && f.HasId) pad.Fingers.Add(f);
        return pad.Fingers.Count > 0 ? pad : null;
    }

    public static List<Pad> FindPads()
    {
        List<Pad> result = new List<Pad>();
        uint n = 0, sz = (uint)Marshal.SizeOf(typeof(Native.RAWINPUTDEVICELIST));
        Native.GetRawInputDeviceList(null, ref n, sz);
        Native.RAWINPUTDEVICELIST[] list = new Native.RAWINPUTDEVICELIST[n];
        Native.GetRawInputDeviceList(list, ref n, sz);
        foreach (Native.RAWINPUTDEVICELIST d in list)
        {
            if (d.Type != 2) continue;
            Pad p = OpenPad(d.Device);
            if (p != null) result.Add(p);
        }
        return result;
    }
}

// Starts the app at sign-in, for this user only.
static class Startup
{
    const string Name = "TouchpadSlider", Base = @"Software\Microsoft\Windows\CurrentVersion\";
    const string Run = Base + "Run", Approved = Base + @"Explorer\StartupApproved\Run";

    static string Command { get { return "\"" + typeof(Startup).Assembly.Location + "\""; } }

    static object Read(string key)
    {
        using (RegistryKey k = Registry.CurrentUser.OpenSubKey(key)) return k == null ? null : k.GetValue(Name);
    }

    // Off when the entry is for another copy of the app, or was switched off in Settings or Task Manager (odd first byte).
    public static bool On
    {
        get
        {
            byte[] approved = Read(Approved) as byte[];
            return string.Equals(Read(Run) as string, Command, StringComparison.OrdinalIgnoreCase)
                && (approved == null || approved.Length == 0 || approved[0] % 2 == 0);
        }
    }

    public static void Set(bool on)
    {
        using (RegistryKey k = Registry.CurrentUser.CreateSubKey(Run))
            if (on) k.SetValue(Name, Command); else k.DeleteValue(Name, false);
        // Forget an earlier choice in Settings, or it would keep the app off.
        using (RegistryKey k = Registry.CurrentUser.OpenSubKey(Approved, true))
            if (k != null) k.DeleteValue(Name, false);
    }
}

static class Program
{
    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length > 0 && args[0] == "--check") return Check();
        if (args.Length > 1 && args[0] == "--preview") return Preview(args[1]);
        if (args.Length > 1 && args[0] == "--seektest") return SeekTest(args[1]);
        bool first;
        using (Mutex mutex = new Mutex(true, "TouchpadSlider.SingleInstance", out first))
        {
            if (!first) return 0;
            Native.SetProcessDPIAware();
            if (TouchWindow.FindPads().Count == 0)
            {
                MessageBox.Show("No Precision touchpad was found.", "Touchpad Slider");
                return 1;
            }
            TouchWindow window = new TouchWindow();
            Indicator indicator = new Indicator();
            indicator.Connect();
            NotifyIcon icon = new NotifyIcon();
            icon.Icon = Logo();
            icon.Text = "Touchpad Slider: right volume, left brightness, bottom seek";
            icon.ContextMenu = TrayMenu();
            icon.Visible = true;
            try { Application.Run(); }
            finally { window.Stop(); icon.Visible = false; icon.Dispose(); }
        }
        return 0;
    }

    static ContextMenu TrayMenu()
    {
        MenuItem startup = new MenuItem("Start with Windows");
        startup.Click += delegate
        {
            try { Startup.Set(!Startup.On); }
            catch (Exception e) { MessageBox.Show("Windows didn't allow this change.\n\n" + e.Message, "Touchpad Slider"); }
        };
        ContextMenu menu = new ContextMenu(new[] { startup, new MenuItem("-"), new MenuItem("Exit", delegate { Application.Exit(); }) });
        // Read again each time, because it can also be changed in Windows Settings.
        menu.Popup += delegate { startup.Checked = Startup.On; };
        return menu;
    }

    // The logo is built into the app. 32512 is the number the compiler gives it; Windows picks the best size.
    static Icon Logo()
    {
        Size size = SystemInformation.SmallIconSize;
        IntPtr handle = Native.LoadImage(Native.GetModuleHandle(null), new IntPtr(32512), 1, size.Width, size.Height, 0);
        return handle == IntPtr.Zero ? SystemIcons.Information : Icon.FromHandle(handle);
    }

    // Plays a slide on the real volume and brightness, saves a picture of each pop-up, then restores both.
    static int Preview(string folder)
    {
        Native.SetProcessDPIAware();
        IntPtr front = Native.GetForegroundWindow();
        Indicator indicator = new Indicator();
        indicator.Connect();
        int volume = Volume.Get(), brightness = Brightness.Get();
        bool ok = true;
        try
        {
            ok &= PreviewOne("volume", Volume.Slider, volume, Volume.Get, indicator, folder);
            Pump(300);
            ok &= PreviewOne("brightness", Brightness.Slider, brightness, Brightness.Get, indicator, folder);
        }
        finally { Volume.Set(volume); Brightness.Set(brightness); }
        bool focus = Native.GetForegroundWindow() == front;
        Console.WriteLine("focus kept: {0}, restored to volume {1} and brightness {2}", focus, Volume.Get(), Brightness.Get());
        return ok && focus ? 0 : 1;
    }

    static bool PreviewOne(string name, Level slider, int before, Func<int> read, Indicator indicator, string folder)
    {
        int sign = before > 50 ? -1 : 1, wanted = before + 30 * sign;
        // Volume only goes down when it can, so the test never unmutes or gets loud.
        if (slider == Volume.Slider && before >= 10) { sign = -1; wanted = before - 9; }
        int parts = Math.Abs(wanted - before) * 2;
        slider.Begin();
        for (int i = 0; i < parts; i++) { slider.Change(0.5 * sign); Pump(8); }
        System.Diagnostics.Stopwatch late = System.Diagnostics.Stopwatch.StartNew();
        while (read() != wanted && late.ElapsedMilliseconds < 1000) Pump(1);
        long lag = late.ElapsedMilliseconds;
        Pump(400);
        int reached = read();
        Rectangle area = Screen.PrimaryScreen.WorkingArea;
        using (Bitmap b = new Bitmap(480, 150))
        {
            using (Graphics g = Graphics.FromImage(b)) g.CopyFromScreen(area.Left + (area.Width - 480) / 2, area.Bottom - 150, 0, 0, b.Size);
            b.Save(System.IO.Path.Combine(folder, name + ".png"));
        }
        bool ok = reached == wanted && !indicator.Visible;
        Console.WriteLine("{0}: {1} {2} -> {3} (wanted {4}), caught up {5} ms after the finger stopped", ok ? "pass" : "FAIL", name, before, reached, wanted, lag);
        return ok;
    }

    // Skips in a 600-second test recording and nothing else. Saves a picture of the playback bar.
    static int SeekTest(string file)
    {
        Native.SetProcessDPIAware();
        Playback.Target t = Playback.Target.Find();
        if (t == null || Math.Abs(t.Length - 600) > 1) { Console.WriteLine("The test recording is not the current player; nothing was changed."); return 2; }
        Indicator indicator = new Indicator();
        indicator.Connect();
        bool ok = true;
        foreach (int wanted in new[] { 120, -30 })
        {
            double before = Playback.Target.Find().Position;
            Playback.Begin();
            for (int i = 0; i < 60; i++) { Playback.Change(wanted / 60.0); Pump(8); }
            Pump(1000);
            double moved = Playback.Target.Find().Position - before;
            bool good = moved > wanted - 2 && moved < wanted + 5;   // it keeps playing meanwhile
            ok &= good && indicator.Visible;
            Console.WriteLine("{0}: skip {1}s moved {2:F1}s, bar shown: {3}", good ? "pass" : "FAIL", wanted, moved, indicator.Visible);
            if (wanted > 0)
                using (Bitmap b = new Bitmap(indicator.Width, indicator.Height))
                {
                    using (Graphics g = Graphics.FromImage(b)) g.CopyFromScreen(indicator.Location, Point.Empty, b.Size);
                    b.Save(file);
                }
            Pump(1600);
        }
        return ok ? 0 : 1;
    }

    static void Pump(int ms)
    {
        int start = Environment.TickCount;
        do { Application.DoEvents(); Thread.Sleep(1); } while (Environment.TickCount - start < ms);
    }

    static int Check()
    {
        List<Pad> pads = TouchWindow.FindPads();
        Console.WriteLine("Touchpads found: " + pads.Count);
        foreach (Pad p in pads)
            Console.WriteLine("  finger slots: {0}, x {1}..{2}, y {3}..{4}", p.Fingers.Count,
                p.Fingers[0].MinX, p.Fingers[0].MaxX, p.Fingers[0].MinY, p.Fingers[0].MaxY);
        bool ok = pads.Count > 0;
        ok &= Expect("right edge up", Edge.Right, 1, 0.97, 0.8, 0.97, 0.3);
        ok &= Expect("right edge down", Edge.Right, -1, 0.97, 0.3, 0.97, 0.8);
        ok &= Expect("left edge up", Edge.Left, 1, 0.03, 0.8, 0.03, 0.3);
        ok &= Expect("left edge down", Edge.Left, -1, 0.03, 0.3, 0.03, 0.8);
        ok &= Expect("bottom to the right", Edge.Bottom, 1, 0.2, 0.96, 0.8, 0.96);
        ok &= Expect("bottom to the left", Edge.Bottom, -1, 0.8, 0.96, 0.2, 0.96);
        ok &= Expect("bottom right corner, up", Edge.Right, 1, 0.97, 0.96, 0.97, 0.4);
        ok &= Expect("bottom right corner, left", Edge.Bottom, -1, 0.97, 0.96, 0.4, 0.96);
        ok &= Expect("bottom, going up", Edge.Bottom, 0, 0.5, 0.96, 0.5, 0.4);
        ok &= Expect("bottom, going diagonal", Edge.Bottom, 0, 0.3, 0.96, 0.7, 0.4);
        ok &= Expect("middle of the pad", Edge.Right, 0, 0.5, 0.8, 0.5, 0.3);
        ok &= Expect("middle to right edge", Edge.Right, 0, 0.5, 0.5, 0.97, 0.4);
        ok &= Expect("middle to left edge", Edge.Left, 0, 0.5, 0.5, 0.03, 0.4);
        ok &= Expect("right edge going inwards", Edge.Right, 0, 0.97, 0.5, 0.5, 0.45);
        ok &= Expect("left edge going inwards", Edge.Left, 0, 0.03, 0.5, 0.5, 0.45);
        ok &= Expect("two fingers from the start", Edge.Right, 0, 0.97, 0.8, 0.97, 0.3, 1);
        ok &= Expect("second finger lands mid-slide", Edge.Right, 1, 0.97, 0.8, 0.97, 0.3, 25);
        ok &= Expect("click and drag on the bottom", Edge.Bottom, 0, 0.2, 0.96, 0.8, 0.96, 0, true);
        double slow = Play(Edge.Right, 0.97, 0.8, 0.97, 0.3, 0, false, 3000), fast = Play(Edge.Right, 0.97, 0.8, 0.97, 0.3, 0, false, 250);
        ok &= Report("volume is the same for slow and fast slides", Math.Abs(slow - fast) < 0.001, slow, fast);
        slow = Play(Edge.Bottom, 0.2, 0.96, 0.8, 0.96, 0, false, 3000); fast = Play(Edge.Bottom, 0.2, 0.96, 0.8, 0.96, 0, false, 250);
        ok &= Report("skipping goes further when fast", fast >= 2 * slow, slow, fast);
        double back = Play(Edge.Right, 0.97, 0.7, 0.97, 0.3, 0, false, 800, true);
        ok &= Report("sliding out and back returns to the start (within 3%)", Math.Abs(back) * Settings.LevelRange < 3, back, 0);
        double wobble = Play(Edge.Right, 0.97, 0.5, 0.97, 0.497, 0, false, 500);
        ok &= Report("a resting finger does nothing", wobble == 0, wobble, 0);
        double first = 0;
        for (double d = 0.001; d < 0.2 && first == 0; d += 0.001)
            if (Play(Edge.Right, 0.97, 0.7, 0.97, 0.7 - d, 0, false, 1000) * Settings.LevelRange >= 0.5) first = d;
        Console.WriteLine("info: slow slide changes the level after {0:P1} of the pad", first);
        ok &= CheckBrightness();
        Console.WriteLine(ok ? "ALL PASSED" : "FAILED");
        return ok ? 0 : 1;
    }

    static bool Report(string name, bool ok, double a, double b)
    {
        Console.WriteLine("{0}: {1} ({2:F3}, {3:F3})", ok ? "pass" : "FAIL", name, a, b);
        return ok;
    }

    // Nudges the real brightness by 1% through the same path a slide uses, then puts it back.
    static bool CheckBrightness()
    {
        int before = Brightness.Get(), delta = before <= 98 ? 1 : -1, now = before;
        try
        {
            Brightness.Slider.Begin();
            Brightness.Slider.Change(delta);
            for (int i = 0; i < 30 && now != before + delta; i++) { Thread.Sleep(100); now = Brightness.Get(); }
        }
        finally { Brightness.Set(before); }
        int restored = -1;
        for (int i = 0; i < 30 && restored != before; i++) { Thread.Sleep(100); restored = Brightness.Get(); }
        bool ok = now == before + delta && restored == before;
        Console.WriteLine("{0}: brightness {1} -> {2} -> {3}", ok ? "pass" : "FAIL", before, now, restored);
        return ok;
    }

    static bool Expect(string name, Edge edge, int sign, double x0, double y0, double x1, double y1, int secondAt = 0, bool click = false)
    {
        double moved = Play(edge, x0, y0, x1, y1, secondAt, click, 500);
        bool ok = !double.IsNaN(moved) && Math.Sign(moved) == sign;
        Console.WriteLine("{0}: {1} ({2:F2})", ok ? "pass" : "FAIL", name, moved);
        return ok;
    }

    // Plays a made-up finger movement through the gesture logic only. Returns the distance, or NaN if it misbehaved.
    static double Play(Edge edge, double x0, double y0, double x1, double y1, int secondAt, bool click, int ms, bool andBack = false)
    {
        double moved = 0;
        int begun = 0, ended = 0;
        bool edgeOk = true;
        Gesture g = new Gesture(delegate(Edge e, double d) { moved += d; edgeOk &= e == edge; }, delegate { }, delegate(Edge e) { begun++; edgeOk &= e == edge; }, delegate { ended++; });
        for (int i = 0; i <= 100; i++)
        {
            double part = andBack ? 1 - Math.Abs(i - 50) / 50.0 : i / 100.0;
            List<Contact> fingers = new List<Contact>();
            Contact c = new Contact();
            c.Id = 1; c.X = x0 + (x1 - x0) * part; c.Y = y0 + (y1 - y0) * part;
            fingers.Add(c);
            if (secondAt > 0 && i >= secondAt) { Contact other = new Contact(); other.Id = 2; other.X = 0.5; other.Y = 0.5; fingers.Insert(0, other); }
            g.Frame(fingers, click, i * ms / 100.0);
        }
        g.Frame(new List<Contact>(), false, ms + 10);
        return edgeOk && begun <= 1 && ended == begun ? moved : double.NaN;
    }
}

static class Native
{
    public const int OK = 0x00110000;
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
    [StructLayout(LayoutKind.Sequential)] public struct RAWINPUTDEVICE { public ushort UsagePage, Usage; public uint Flags; public IntPtr Target; }
    [StructLayout(LayoutKind.Sequential)] public struct RAWINPUTDEVICELIST { public IntPtr Device; public uint Type; }
    [StructLayout(LayoutKind.Explicit, Size = 72)]
    public struct VALUECAPS
    {
        [FieldOffset(0)] public ushort UsagePage;
        [FieldOffset(6)] public ushort Link;
        [FieldOffset(40)] public int Min;
        [FieldOffset(44)] public int Max;
        [FieldOffset(56)] public ushort Usage;
    }
    [DllImport("user32.dll", SetLastError = true)] public static extern bool RegisterRawInputDevices(RAWINPUTDEVICE[] d, uint n, uint size);
    [DllImport("user32.dll")] public static extern uint GetRawInputData(IntPtr h, uint cmd, IntPtr data, ref uint size, uint header);
    [DllImport("user32.dll")] public static extern uint GetRawInputDeviceList([In, Out] RAWINPUTDEVICELIST[] list, ref uint n, uint size);
    [DllImport("user32.dll", EntryPoint = "GetRawInputDeviceInfoW")] public static extern uint GetRawInputDeviceInfo(IntPtr h, uint cmd, IntPtr data, ref uint size);
    [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
    [DllImport("user32.dll")] public static extern bool ClipCursor(ref RECT r);
    [DllImport("user32.dll", EntryPoint = "ClipCursor")] public static extern bool ClipCursorOff(IntPtr none);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr GetModuleHandle(string name);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr LoadImage(IntPtr module, IntPtr name, uint type, int width, int height, uint flags);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("dwmapi.dll")] public static extern int DwmSetWindowAttribute(IntPtr h, int attr, ref int value, int size);
    [DllImport("hid.dll")] public static extern int HidP_GetCaps(IntPtr pre, [Out] ushort[] caps);
    [DllImport("hid.dll")] public static extern int HidP_GetValueCaps(int type, [Out] VALUECAPS[] caps, ref ushort n, IntPtr pre);
    [DllImport("hid.dll")] public static extern int HidP_GetUsageValue(int type, ushort page, ushort link, ushort usage, out uint value, IntPtr pre, byte[] report, uint len);
    [DllImport("hid.dll")] public static extern int HidP_GetUsages(int type, ushort page, ushort link, [Out] ushort[] usages, ref uint n, IntPtr pre, byte[] report, uint len);
}
