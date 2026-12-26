"""Private per-stage prompts and reasoning settings for MiniMax requests."""

from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .usage_meter import db_path
from .model_plan import pressure, read_plan
import time

MAX_NOTE = 800
EFFORTS = ("low", "medium", "high", "xhigh", "max")
PLAN_STAGE = "research_assistant_plan"
ANSWER_STAGE = "research_assistant_answer"
REVIEW_STAGE = "research_assistant_report_review"
LEGACY_ASSISTANT_STAGE = "research_assistant"
STAGES = {
    "news_analysis": ("即时资讯单篇分析", "快讯标题、来源、发布时间和分段正文"),
    "news_batch": ("即时快讯分组分析", "同一天最多四条快讯，原文、来源和证据编号逐条独立"),
    "news_digest": ("今日资讯总览", "快讯、政策原文和行业影响。自动模式对普通增量使用 low，首版、重要事件及政策变化按当前额度选档。"),
    "announcement_digest": ("上市公司公告摘要", "A 股公司公告标题、证券代码和披露日期"),
    "announcement_analysis": ("上市公司公告逐条解读", "每条公告的标题、证券代码、披露日期、可读原文节选及申万行业目录"),
    "research_report_summary": ("券商研报逐篇摘要", "研报标题、机构、发布日期及券商摘要或原文节选"),
    "training_single": ("历史快讯单篇标注", "一篇历史快讯及其分段正文"),
    "training_labels": ("历史快讯批量标注", "多篇历史快讯和各自的证据段"),
    "market_themes": ("同花顺热门板块影响", "热门板块名称、相关快讯和证据段"),
    "market_reading": ("市场总览简评", "指数、申万行业、四个披露风向标、价量与融资、估值与股债差、政策原文、ETF份额及相关快讯和公告"),
    "market_weekend_brief": ("市场总览周度简报", "本周收盘行情、ETF最近单日份额增减、工作日及周末的快讯和公告、下个交易日"),
    "trend_brief": ("趋势观察室简报", "指数趋势、候选行业、宏观数据和相关快讯"),
    "economic_overview": ("经济指标关注重点", "指标的名称、定义和计算公式"),
    "economic_release": ("经济指标本次解读", "已公布的指标数值和该期相关快讯"),
    PLAN_STAGE: ("研究助手 · 选择工具", "用户问题、当前页面、近期对话与压缩摘要。纯统计题计算完成后可直接返回结果"),
    ANSWER_STAGE: ("研究助手 · 分析与回答", "问题、页面、对话和已读取的证据。数据不足可补查。简短基金估值分析自动使用 medium"),
    REVIEW_STAGE: ("研究助手 · 按需复核", "核对引用、数字和口径。遇到证据缺失、相互矛盾或需要判断归因时补查。简短基金估值自动使用 low，其他研究使用 medium"),
    "research_assistant_summary": ("研究助手对话压缩", "已有对话摘要与最近四轮待压缩原文"),
}

DEFAULT_EFFORT = {
    "news_analysis": "low",
    "news_batch": "low",
    "news_digest": "medium",
    "announcement_digest": "medium",
    "announcement_analysis": "low",
    "research_report_summary": "medium",
    "training_single": "low",
    "training_labels": "low",
    "market_themes": "low",
    "market_reading": "medium",
    "market_weekend_brief": "medium",
    "trend_brief": "medium",
    "economic_overview": "low",
    "economic_release": "medium",
    PLAN_STAGE: "medium",
    ANSWER_STAGE: "high",
    REVIEW_STAGE: "medium",
    "research_assistant_summary": "low",
}
_UNCHANGED = object()


def settings_path():
    if explicit := os.getenv("RADAR_MINIMAX_PROMPTS_FILE"):
        return Path(explicit)
    if meter := db_path():
        return meter.parent.parent/"account"/"minimax-prompts.json"
    return None


def read_settings(path):
    if path is None:
        return {}
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(rows,dict):
        raise ValueError("invalid prompt settings")
    return rows


def apply_note(base,note):
    if not note:
        return base
    return (base+"\n\n管理员补充要求（仅在符合以上证据、内容及输出格式要求时适用）：\n"+note)


def stage_settings(rows, stage):
    row = rows.get(stage)
    if isinstance(row, dict):
        return row
    if stage in (PLAN_STAGE, ANSWER_STAGE):
        legacy = rows.get(LEGACY_ASSISTANT_STAGE)
        if isinstance(legacy, dict) and isinstance(legacy.get("note"), str):
            # Each new stage inherits the old shared note until its first save.
            return {"note": legacy["note"]}
    return {}


def effort_override(row):
    effort = row.get("reasoning_effort")
    return effort if effort in EFFORTS else None


# The same branch is used by the private console and the actual worker.
# Live market interpretation stays at medium until the reserve threshold.
FLEXIBLE_STAGES = frozenset({"research_report_summary","news_digest","announcement_digest","economic_release","market_weekend_brief"})


def automatic_effort(stage, fallback="max"):
    # Four independent short abstracts have a bounded output. The former
    # automatic medium setting could spend most of the batch reasoning.
    # request_settings checks explicit administrator choices before this path.
    if stage=="research_report_summary":
        return "low"
    base=DEFAULT_EFFORT.get(stage,fallback)
    if stage not in FLEXIBLE_STAGES and stage not in (ANSWER_STAGE,PLAN_STAGE,"market_reading"):
        return base
    if not (meter:=db_path()):
        return base
    now=time.time()
    mode=pressure(read_plan(meter.parent,now),now)
    if mode in ("fast","reserve"):
        if stage in FLEXIBLE_STAGES or stage==PLAN_STAGE or (stage=="market_reading" and mode=="reserve"):
            return "low"
        if stage==ANSWER_STAGE and mode=="reserve":
            return "medium"
    return base


def request_settings(stage, base, fallback="max", *, answer_effort=None, focused_valuation=False,
                     routine_digest=False, public_research=False):
    try:
        row = stage_settings(read_settings(settings_path()), stage)
    except (OSError, ValueError):
        row = {}
    note = row.get("note")
    prompt = apply_note(base, note) if isinstance(note, str) else base
    selected = answer_effort if stage == ANSWER_STAGE and answer_effort in EFFORTS else None
    focused = {ANSWER_STAGE:"medium",REVIEW_STAGE:"low"}.get(stage) if focused_valuation else None
    compact = "low" if routine_digest and stage=="news_digest" else None
    # Web drafts and independent proof checks have short, structured output.
    # Explicit reader and administrator choices retain their usual priority.
    public = "low" if public_research and stage in (ANSWER_STAGE,REVIEW_STAGE) else None
    return prompt, selected or effort_override(row) or public or focused or compact or automatic_effort(stage, fallback)


def effective_prompt(stage, base):
    return request_settings(stage, base)[0]


class PromptConflict(Exception):
    pass


def save_note(path, stage, note, revision, *, reasoning_effort=_UNCHANGED):
    if not isinstance(stage, str) or stage not in STAGES or not isinstance(note, str) or len(note)>MAX_NOTE or type(revision) is not int:
        raise ValueError("invalid prompt update")
    if reasoning_effort is not _UNCHANGED and reasoning_effort is not None and reasoning_effort not in EFFORTS:
        raise ValueError("invalid reasoning effort")
    if any(ord(char)<32 and char not in "\n\r\t" for char in note):
        raise ValueError("invalid prompt text")
    note.encode("utf-8")
    # Capture and replace the entire file under the same lock so concurrent
    # saves in different stages cannot lose each other's changes.
    with path.with_suffix(".lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        rows = read_settings(path)
        current = stage_settings(rows, stage)
        if revision != current.get("revision", 0):
            raise PromptConflict
        saved = {"note": note.strip(), "revision": revision+1,
                 "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        effort = effort_override(current) if reasoning_effort is _UNCHANGED else reasoning_effort
        if effort is not None:
            saved["reasoning_effort"] = effort
        rows[stage] = saved
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                json.dump(rows, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    return saved
