"""Receive curated, attributed long-form news on an otherwise unused primary slot."""
from datetime import datetime
import fcntl
import os
from pathlib import Path
from html.parser import HTMLParser
import re
import time
import unicodedata

from pipeline.calendar import SHANGHAI, shanghai_now
from pipeline.data_service import gate_delay, reserve_request
from pipeline.stock_api import _Client, _Failure

CHANNEL = "major_news"
SOURCE = "stock_api:" + CHANNEL
# Headlines are newest-first. Bound the long HTML batch so that one large
# edition does not exhaust the shared client's 4 MiB response ceiling.
LIMIT = 100
MAX_TEXT = 12000
COLUMNS = "pub_time,src,title,content"


class _Body(HTMLParser):
    """Recover visible text only. Never resolve remote resources or keep markup."""
    skip = {"head", "script", "style", "noscript", "svg", "form", "iframe", "template", "object",
            "button", "canvas", "video", "audio", "nav", "footer", "aside", "select", "textarea"}
    breaks = {"p", "div", "li", "br", "hr", "article", "section", "blockquote", "tr", "td", "h1", "h2", "h3"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        if tag in self.skip:
            self.hidden.append(tag)
        elif tag in self.breaks and not self.hidden:
            self.text.append(" ")

    def handle_endtag(self, tag):
        if self.hidden:
            if self.hidden[-1] == tag:
                self.hidden.pop()
        elif tag in self.breaks:
            self.text.append(" ")

    def handle_data(self, value):
        if not self.hidden:
            self.text.append(value)


def visible(value, limit):
    if not isinstance(value, str) or not 0 < len(value) <= limit:
        raise ValueError("bad news field")
    parser = _Body()
    parser.feed(value)
    parser.close()
    text = "".join(parser.text)
    if re.search(r"<\s*/?\s*[a-zA-Z!]", text):
        raise ValueError("encoded markup")
    return " ".join(re.sub(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]", " ", text).split())


def dispatch(raw, secret):
    """Validate the publisher independently. A media name never grants official status."""
    if not isinstance(raw, dict):
        raise ValueError("bad story")
    publisher = raw.get("src")
    if not isinstance(publisher, str):
        raise ValueError("missing source")
    publisher = unicodedata.normalize("NFC", publisher.strip())
    if (not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9·.（）() 、&-]{2,40}", publisher)
            or not re.search(r"[A-Za-z\u3400-\u9fff]", publisher)
            or secret and secret.strip() and secret.strip() in publisher):
        raise ValueError("bad publisher")
    title = visible(raw["title"], 2000)
    body = visible(raw["content"], 256000)
    if not title or len(title) > 300 or len(body) < 14:
        raise ValueError("empty story")
    return {"datetime": raw["pub_time"], "title": title, "content": body, "channels": ""}, publisher


MARKETS = re.compile(r"上证指数|深证成指|创业板指|沪深两市|沪深300|恒生指数|恒生科技|北交所|上交所|深交所|"
                     r"中国证券|A股|港股|美股|标普500|纳斯达克|道琼斯|人民币|国债收益率|债券市场|"
                     r"美元指数|原油|金价|国际油价|外汇|工业利润|制造业|经济增长|消费品|对外贸易|"
                     r"企业利润|信贷|存款利率|财政部|货币政策|投资基金|ETF|保险资金|养老金|社保基金", re.I)


def matches(item):
    return bool(MARKETS.search(item["title"] + " " + item["full_text"][:160]))


def is_major(item):
    return item.get("provider") == "stock_api" and item.get("source_id") == SOURCE


def excerpt(item):
    """An article excerpt is distinct from an issuer release or a full-text analysis."""
    if not is_major(item):
        return ""
    text = item.get("full_text")
    if not isinstance(text, str) or not 14 <= len(text.strip()) <= MAX_TEXT:
        return ""
    head = text[:500]
    end = max(head.rfind(mark) for mark in "。！？")
    return head[:end+1] if end >= 120 else head.rstrip() + ("…" if len(text) > len(head) else "")


class _IdleClient(_Client):
    request_fields = {CHANNEL: COLUMNS}

    def reserve(self, api, options):
        # Recovery has first refusal. Never wait for a worker holding its lock.
        # Release the short admission lock before reading the response body.
        gate = Path(os.environ["RADAR_SERVICE_GATE_FILE"])
        with gate.with_suffix(".lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise _Failure("relay_busy", deferred=True) from None
            return self.start(api, options)

    @staticmethod
    def start(api, options):
        # Delayed ETF batches may already have shifted the next free slot.
        # Use that instant only and never enter the following announcement slot.
        now = time.time()
        at = datetime.fromtimestamp(now, SHANGHAI)
        left = 23.98 - at.second - at.microsecond / 1e6
        if api != CHANNEL or at.minute % 10 != 9 or at.second not in (22, 23) or left <= 0:
            raise _Failure("relay_busy", deferred=True)
        cooldown, gap = gate_delay(api)
        if cooldown or gap >= left:
            raise _Failure("relay_busy", deferred=True)
        if gap:
            time.sleep(gap)
        if time.time() - now >= left:
            raise _Failure("relay_busy", deferred=True)
        cooldown, gap, reason, event = reserve_request(api, 6, .001, **options)
        if cooldown or reason or gap or event is None:
            raise _Failure("relay_busy", deferred=True)
        return event


def primary(api, params):
    # Only admission is time-critical. A slow response should not discard
    # the only batch while no lock is held and other collectors proceed.
    client = _IdleClient("", {"max_requests": 1, "timeout_seconds": 12, "budget_seconds": 24}, shanghai_now())
    return client.request_primary(api, params)
