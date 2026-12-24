import importlib
import time
import traceback
from pathlib import Path


def run(page, stores=None):
    import worker

    while True:
        try:
            if stores is None:
                importlib.reload(worker).collect(page)
            else:
                import store_list

                store_list.run(page, stores)
            return
        except Exception:
            with open("issues.log", "a", encoding="utf8") as f:
                traceback.print_exc(file=f)
            print("paused", flush=True)
            for i in range(3600):
                if Path("retry.flag").exists():
                    Path("retry.flag").unlink()
                    break
                time.sleep(1)
            else:
                return
