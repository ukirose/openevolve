"""A timer sends a signal every millisecond, the handler calls set() as request_shutdown() does, the main thread polls is_set()."""
import faulthandler, multiprocessing as mp, signal, sys, threading, time
ev = {"mp": mp.Event, "threading": threading.Event}[sys.argv[1]]()
count = 0
def handler(*args):
    global count
    count += 1
    ev.set()
signal.signal(signal.SIGALRM, handler)
faulthandler.dump_traceback_later(6, exit=True)
signal.setitimer(signal.ITIMER_REAL, 0.001, 0.001)
end = time.monotonic() + 3
import atexit
while time.monotonic() < end:
    ev.is_set()
signal.setitimer(signal.ITIMER_REAL, 0)
faulthandler.cancel_dump_traceback_later()
print(sys.version.split()[0], sys.argv[1], "no block after", count, "signals")
