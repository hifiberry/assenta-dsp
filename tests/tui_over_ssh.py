"""Drive hbdsp-tui on a Pi over SSH in a pseudo-terminal and print the screen
(needs pyte). Evidence that the TUI works in a real terminal; not a pytest test.
Usage: python tests/tui_over_ssh.py  (edit the ssh target below)."""
import fcntl, os, pty, select, struct, sys, termios, time
import pyte

COLS, ROWS = 150, 45
cmd = ["ssh", "-tt", os.environ.get("HBDSP_PI", "pi@raspberrypi"),
       "cd ~/hbdsp && (aplay -q -D hw:0 -f S32_LE -c 8 -r 48000 -d 40 /dev/zero &) ; sleep 1; "
       "TERM=xterm-256color .venv/bin/hbdsp bypass off && TERM=xterm-256color .venv/bin/hbdsp-tui"]
pid, fd = pty.fork()
if pid == 0:
    os.execvp(cmd[0], cmd)
fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
screen = pyte.Screen(COLS, ROWS)
stream = pyte.ByteStream(screen)


def pump(secs):
    end = time.time() + secs
    while time.time() < end:
        r, _, _ = select.select([fd], [], [], 0.1)
        if r:
            try:
                stream.feed(os.read(fd, 65536))
            except OSError:
                return


def key(s, wait=0.4):
    os.write(fd, s.encode())
    pump(wait)


pump(6)
key("\x1b[Z")                    # shift+tab: focus the channel list
for _ in range(3):
    key("\x1b[B")                # down to ch 3
key("\t")                        # back to the pre table
key("a", 1.0)                    # add: dialog with PEQ 1000 Hz Q 0.707 0 dB
key("\t"); key("\t"); key("\t")  # type -> freq -> Q -> gain
key("\x7f"); key("6")            # gain 6
key("\r", 2.5)                   # submit
print("\n".join(line.rstrip() for line in screen.display))
key("q", 2.0)
