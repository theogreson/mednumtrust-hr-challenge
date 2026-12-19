"""Run the jury's eval/evaluate.py unchanged, with a pause before each /chat call.

Why: the free Groq tier allows 8,000 tokens per minute per model. A SQL question uses about 1,400 tokens and a
document answer about 900, so questions sent back to back hit the limit within a minute and the bot falls back
to its no-model answers. That measures the quota, not the bot. The pause is not counted in the latencies.

  python solution/benchmarks/paced_eval.py --pace 12 -- --questions ... --config ... --endpoint ... --team ... --out results/

Everything after `--` goes to evaluate.py as it is.
"""
import importlib.util, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

class PausedClock:
    """evaluate.py's `time` module, minus the pauses: time() moves back by every second spent pausing."""
    def __init__(self): self.paused = 0.0
    def time(self): return time.time() - self.paused
    def sleep(self, s): time.sleep(s)
    def pause(self, s):
        time.sleep(s); self.paused += s
    def __getattr__(self, name): return getattr(time, name)

def main(argv):
    pace, rest = 12.0, argv
    if "--" in argv:
        mine, rest = argv[:argv.index("--")], argv[argv.index("--") + 1:]
        if "--pace" in mine: pace = float(mine[mine.index("--pace") + 1])
    spec = importlib.util.spec_from_file_location("jury_evaluate", ROOT / "eval" / "evaluate.py")
    ev = importlib.util.module_from_spec(spec); spec.loader.exec_module(ev)
    clock = ev.time = PausedClock()
    chat = ev.HttpBot.chat
    def paced_chat(self, payload):
        clock.pause(pace)
        return chat(self, payload)
    ev.HttpBot.chat = paced_chat
    sys.argv = ["evaluate.py", *rest]
    ev.main()

if __name__ == "__main__":
    main(sys.argv[1:])
