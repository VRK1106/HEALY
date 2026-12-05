"""Process entry point of sentinel-core."""
import logging
import signal
import sys
import threading
import time

import redis

from .actions.render_actions import RenderClient, configured
from .audit.sync import Sync
from .collect.docker_stats import DockerHost
from .config import Settings
from .engine import Engine
from .kb.seed import load_invented, seed
from .llm.router import Router
from .notify.telegram_bot import Telegram
from .store import Store

PROBE_PERIOD_S = 0.5
CLOUD_PERIOD_S = 15
SYNC_PERIOD_S = 2


def loop(stop: threading.Event, period: float, step, name: str):
    while not stop.is_set():
        started = time.time()
        try:
            step()
        except Exception:
            logging.getLogger(name).exception("%s step failed", name)
            stop.wait(2)
        stop.wait(max(0.05, period - (time.time() - started)))


def main():
    logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for noisy in ("httpx", "httpcore", "drain3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    log = logging.getLogger("sentinel")
    s = Settings()
    store = Store(f"{s.data_dir}/sentinel.db")
    llm = Router(s, usage=store.add_usage)
    notifier = Telegram(s.telegram_token, s.telegram_allowed, s.telegram_api)
    host = DockerHost(s.project, s.app_network, s.quarantine_network, s.project_dir)
    flags = redis.Redis(host=s.redis_host, decode_responses=True, socket_timeout=2)
    engine = Engine(s, store, host, llm, notifier, redis_client=flags,
                    render=RenderClient(s) if configured(s) else None)
    seed(store, llm)
    if added := load_invented(store, llm, f"{s.project_dir}/data/adaption"):
        log.info("loaded %d invented knowledge rows", added)
    engine.recover()
    log.info("sentinel-core up: mode=%s models=%s telegram=%s cloud=%s", engine.mode, llm.available(),
             notifier.enabled, "render" if configured(s) else "local stand-in")

    threading.Thread(target=llm.warm, daemon=True).start()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    workers = [threading.Thread(target=engine.work, args=(stop,), daemon=True)]

    def start(period, step, name):
        workers.append(threading.Thread(target=loop, args=(stop, period, step, name), daemon=True))

    start(PROBE_PERIOD_S, lambda: engine.probes.fire("gateway", s.gateway_url + "/api/order"), "probe")
    if s.canary_url:
        start(CLOUD_PERIOD_S, engine.probe_cloud, "canary")
    if s.control_url:
        sync = Sync(engine, s.control_url, s.control_token)
        start(SYNC_PERIOD_S, sync.once, "sync")
    if notifier.enabled:
        start(0.1, lambda: notifier.poll(engine.resolve_approval), "telegram")
    for worker in workers:
        worker.start()
    try:
        loop(stop, s.sample_s, engine.tick, "watch")
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":
    main()
