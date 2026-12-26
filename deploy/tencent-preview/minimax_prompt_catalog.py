"""Show the same built-in templates used by the live MiniMax workers."""

from functools import lru_cache

from pipeline.minimax_prompts import (
    ANSWER_STAGE, DEFAULT_EFFORT, EFFORTS, MAX_NOTE, PLAN_STAGE, REVIEW_STAGE, STAGES,
    apply_note, effort_override, read_settings, stage_settings, automatic_effort,
)


@lru_cache(maxsize=1)
def templates():
    from pipeline.minimax_news import system_prompt
    from cloud_news import DIGEST_PROMPT
    from news_batch import PROMPT as NEWS_BATCH_PROMPT
    from company_announcements import PROMPT as ANNOUNCEMENT_PROMPT
    from announcement_analysis import PROMPT as ANNOUNCEMENT_ANALYSIS_PROMPT
    from economic_calendar import PROMPT as ECONOMIC_PROMPT, RELEASE_PROMPT
    from market_insights import THEME_PROMPT
    from market_reading import PROMPT as MARKET_PROMPT
    from research_assistant import ANSWER_PROMPT, PLAN_PROMPT, REVIEW_PROMPT, SUMMARY_PROMPT
    from research_report_library import PROMPT as RESEARCH_REPORT_PROMPT
    from training_news import BATCH_PROMPT
    from trend_brief import PROMPT as TREND_PROMPT
    from weekend_brief import PROMPT as WEEKEND_PROMPT

    return {"news_analysis":system_prompt(),"news_batch":NEWS_BATCH_PROMPT,"news_digest":DIGEST_PROMPT,"announcement_digest":ANNOUNCEMENT_PROMPT,
            "announcement_analysis":ANNOUNCEMENT_ANALYSIS_PROMPT,
            "research_report_summary":RESEARCH_REPORT_PROMPT,
            "training_single":system_prompt(),
            "training_labels":BATCH_PROMPT,"market_themes":THEME_PROMPT,"market_reading":MARKET_PROMPT,
            "market_weekend_brief":WEEKEND_PROMPT,"trend_brief":TREND_PROMPT,
            "economic_overview":ECONOMIC_PROMPT,"economic_release":RELEASE_PROMPT,
            PLAN_STAGE:PLAN_PROMPT,ANSWER_STAGE:ANSWER_PROMPT,REVIEW_STAGE:REVIEW_PROMPT,
            "research_assistant_summary":SUMMARY_PROMPT}


def prompt_item(stage,row):
    label, inputs = STAGES[stage]
    base = templates()[stage]
    note = row.get("note","")
    override = effort_override(row)
    automatic = automatic_effort(stage)
    variants = {}
    if stage in (PLAN_STAGE,ANSWER_STAGE,REVIEW_STAGE):
        import research_native as native
        prompt={PLAN_STAGE:native.PLAN_PROMPT,ANSWER_STAGE:native.ANSWER_PROMPT,
                REVIEW_STAGE:native.REVIEW_PROMPT}[stage]
        variants["tool_prompt"]=apply_note(prompt,note)
        inquiry=native.inquiry
        web={PLAN_STAGE:prompt+"\n"+inquiry.PLAN+"\n"+inquiry.MUST,
             ANSWER_STAGE:inquiry.WRITE,REVIEW_STAGE:inquiry.REVIEW}
        variants["public_prompt"]=apply_note(web[stage],note)
        if stage==ANSWER_STAGE:
            variants["computed_prompt"]=apply_note(native.FINAL_PROMPT,note)
    if stage in (ANSWER_STAGE, REVIEW_STAGE):
        from research_assistant import FUND_ANSWER_PROMPT, FUND_REVIEW_PROMPT
        variants["focused_prompt"]=apply_note(FUND_ANSWER_PROMPT if stage==ANSWER_STAGE else FUND_REVIEW_PROMPT,note)
    if stage=="market_weekend_brief":
        from weekend_brief import RETRY_PROMPT
        variants["retry_prompt"]=apply_note(RETRY_PROMPT+"\n（按本轮实际待更新栏目生成 JSON 示例）",note)
    if stage=="announcement_analysis":
        from announcement_analysis import CORRECTIONS
        variants["corrections"]=list(CORRECTIONS.values())
    return {**variants,"id":stage,"label":label,"inputs":inputs,"system_prompt":apply_note(base,note),
            "note":note,"revision":row.get("revision",0),"saved_at":row.get("saved_at"),
            "reasoning_effort":override or automatic, "automatic_reasoning_effort":automatic,
            "reasoning_effort_override":override,"default_reasoning_effort":DEFAULT_EFFORT[stage],
            "reasoning_effort_fixed":False}


def catalog(path):
    rows = read_settings(path)
    return {"max_note":MAX_NOTE,"reasoning_efforts":list(EFFORTS),
            "stages":[prompt_item(stage,stage_settings(rows,stage)) for stage in STAGES]}
