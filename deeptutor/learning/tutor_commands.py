"""Slash commands and exam-intent detection for Private Tutor mode."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal

CommandKind = Literal["turn", "client"]


@dataclass(frozen=True, slots=True)
class TutorCommand:
    id: str
    name: str
    name_en: str
    desc: str
    desc_en: str
    kind: CommandKind
    arg: str = ""
    arg_en: str = ""


COMMANDS: tuple[TutorCommand, ...] = (
    TutorCommand(
        id="explain",
        name="详细解释",
        name_en="Explain Simpler",
        desc="刚才那段换个更简单的说法重讲，不往下推进",
        desc_en="Re-explain the last point more simply without advancing",
        kind="turn",
        arg="想用什么打比方（可留空）",
        arg_en="Optional analogy or focus",
    ),
    TutorCommand(
        id="example",
        name="举个例子",
        name_en="Concrete Example",
        desc="给一个具体可感的例子或反例，再抛一个检验问题",
        desc_en="Give a concrete example then ask one check question",
        kind="turn",
        arg="想贴合什么场景（可留空）",
        arg_en="Optional domain or scenario",
    ),
    TutorCommand(
        id="summarize",
        name="总结对话",
        name_en="Summarize",
        desc="把这一节到现在聊过的收成要点，指出还悬着什么",
        desc_en="Summarize key points covered and remaining gaps",
        kind="turn",
    ),
    TutorCommand(
        id="quiz",
        name="自测练习",
        name_en="Quick Self-Check",
        desc="就已经讲过的内容出题自测 —— 不计入考核闸门分数",
        desc_en="Give an informal self-check (does not count toward gate score)",
        kind="turn",
        arg="侧重哪个点（可留空）",
        arg_en="Optional focus",
    ),
    TutorCommand(
        id="deeper",
        name="深度剖析",
        name_en="Go Deeper",
        desc="先检索或深入机制边界，带你往深一层抠清楚",
        desc_en="Dig deeper into underlying mechanisms and edge cases",
        kind="turn",
        arg="想深挖哪一块（可留空）",
        arg_en="Optional topic to dig into",
    ),
    TutorCommand(
        id="roadmap",
        name="知识地图",
        name_en="Knowledge Map",
        desc="打开 DAG 知识地图，查看前置依赖与解锁进度",
        desc_en="Open the DAG knowledge map and unlock progress",
        kind="client",
    ),
)

_COMMAND_BY_ID: dict[str, TutorCommand] = {cmd.id: cmd for cmd in COMMANDS}
_SLASH_RE = re.compile(r"^/([a-zA-Z]+)(?=$|\s)([\s\S]*)$")
_STRIP_PUNCT_RE = re.compile(r"[\s，,。.！!？?~～]+")
_EXAM_INTENT_RE = re.compile(
    r"^(?:好|好的|那|那就|行|嗯)*(?:现在)?(?:就)?(?:开考|考我|考考我|开始考试|开始考核|我要考试|可以考了)(?:吧|了|啊|呀)?$"
)


@dataclass(frozen=True, slots=True)
class ParsedTutorCommand:
    cmd: TutorCommand
    args: str


def command_menu() -> list[dict[str, str]]:
    """Return command definitions for the UI slash menu."""
    return [
        {
            "id": cmd.id,
            "name": cmd.name,
            "name_en": cmd.name_en,
            "desc": cmd.desc,
            "desc_en": cmd.desc_en,
            "kind": cmd.kind,
            "arg": cmd.arg,
            "arg_en": cmd.arg_en,
        }
        for cmd in COMMANDS
    ]


def parse_tutor_command(text: str | None) -> ParsedTutorCommand | None:
    """Parse a leading `/command [args]` if it matches a known command word."""
    raw = str(text or "").strip()
    match = _SLASH_RE.match(raw)
    if not match:
        return None
    cmd = _COMMAND_BY_ID.get(match.group(1).lower())
    if cmd is None:
        return None
    return ParsedTutorCommand(cmd=cmd, args=match.group(2).strip())


def format_command_text(cmd: TutorCommand, args: str = "") -> str:
    """Convert a slash command to natural prose for durable transcript history."""
    tail = args.strip()
    bodies = {
        "explain": (
            f"刚才那段没太懂，换个更简单的说法重讲一遍，用 {tail} 打个比方"
            if tail
            else "刚才那段没太懂，换个更简单的说法重讲一遍"
        ),
        "example": (
            f"针对「{tail}」这个场景举一个具体例子带我理解"
            if tail
            else "给一个具体可感的真实例子帮我理解刚才这个点"
        ),
        "summarize": (
            f"把这一节到现在聊过的收个尾，重点梳理：{tail}"
            if tail
            else "把这一节到现在聊过的收个尾"
        ),
        "quiz": (
            f"就已经讲过的内容考我几道自测，侧重：{tail}"
            if tail
            else "就已经讲过的内容考我几道，我先自测一下"
        ),
        "deeper": (
            f"我想往深一层抠，重点深挖：{tail}"
            if tail
            else "先检索或结合一手细节，带我往深一层剖析这一段"
        ),
        "roadmap": "查看知识地图",
    }
    return f"[{cmd.name}] {bodies.get(cmd.id, tail or cmd.desc)}"


def command_directive(cmd_id: str, args: str = "") -> str:
    """Return the turn-scoped prompt instruction for a parsed slash command."""
    tail = args.strip()
    if cmd_id == "explain":
        extra = f"学习者点名用这个角度/比方：「{tail}」。" if tail else ""
        return (
            "## 指令：详细解释（这一轮由它说了算）\n"
            f"学习者没听懂刚才那段。换一个**更日常、更直白**的说法重讲一次；{extra}\n"
            "- 只重讲刚才那个点，**不许引入新概念**，也不往下推进。\n"
            "- 依然不超过 400 字；结尾抛一个非常具体的确认问题，确保他真的接上了。"
        )
    if cmd_id == "example":
        extra = f"尽量贴合学习者指定的场景：「{tail}」。" if tail else "尽量贴合学习者档案里熟悉的背景。"
        return (
            "## 指令：举个例子（这一轮由它说了算）\n"
            f"给一个具体到有数字或有情节的真实例子（不要泛泛而谈），把这个点的机制走一遍。{extra}\n"
            "- 讲完例子立刻停住，结尾抛一个围绕这个例子的小问题（只问一个）。"
        )
    if cmd_id == "summarize":
        focus = f"（学习者特别想收拢：{tail}）" if tail else ""
        return (
            f"## 指令：总结对话（这一轮由它说了算）{focus}\n"
            "把这一节到现在聊过的内容收个尾，三部分：\n"
            "1. 已经弄清的机制（2-3 条，用他自己的话或刚才聊过的例子，别照抄百科）\n"
            "2. 还有哪里悬着或刚才卡过的（没有就略过，别硬凑）\n"
            "3. 下一步建议：继续针对某块补一补，还是直接点上方「考我」按钮过关。"
        )
    if cmd_id == "quiz":
        focus = f"重点考这一块：「{tail}」。" if tail else ""
        return (
            "## 指令：非正式自测（这一轮由它说了算）\n"
            f"就已经讲过的内容出 2-3 道轻量自测题（选择或简答），帮他热身，不计入正式过关分数。{focus}\n"
            "- **不许给出答案**，**不许自己打分或宣布通过**；明确提醒：正式过关请点上方「考我」按钮由独立考官出题。\n"
            "- 这一轮放开 400 字和「结尾恰好一个问题」的限制，让这几道自测题写完整。"
        )
    if cmd_id == "deeper":
        focus = f"深挖重点：「{tail}」。" if tail else ""
        return (
            "## 指令：深度剖析（这一轮由它说了算）\n"
            f"不要只停留在表层直觉，往机制底层、边界条件或反例深抠一步。{focus}\n"
            "- 如有课程材料或知识库可用，先检索对照；讲清一条深层机制后停住，结尾抛 1 个有区分度的问题。"
        )
    return ""


def wants_formal_exam(text: str | None) -> bool:
    """Detect short standalone exam requests like '考我' / '开考'."""
    cleaned = _STRIP_PUNCT_RE.sub("", str(text or "").strip())
    return bool(_EXAM_INTENT_RE.match(cleaned))


__all__ = [
    "COMMANDS",
    "ParsedTutorCommand",
    "TutorCommand",
    "command_directive",
    "command_menu",
    "format_command_text",
    "parse_tutor_command",
    "wants_formal_exam",
]
