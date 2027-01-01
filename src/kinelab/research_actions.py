"""One analyst connection to a closed identification panel and a named source."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from secrets import token_urlsafe

from .analysis import Identification, StudyAnalysis
from .event_list import EventList, WindowRef
from .forensics import CuePlan, compare_cue


@dataclass(frozen=True)
class StudyGrant:
    caller: str
    protocol: str
    cue: str
    window: WindowRef


@dataclass(frozen=True)
class StudyReview:
    """Bind a display-safe window and advance revision on every grant or evidence change.
    Return None during updates or when access is unavailable.
    """

    analysis: StudyAnalysis
    rows: tuple[Identification, ...]
    plan: CuePlan
    approved: StudyGrant
    authorize: Callable[[], tuple[str, StudyGrant] | None]
    revision: Callable[[], int | None]
    load: Callable[[WindowRef], EventList]


def unavailable():
    return {
        "status": "unavailable",
        "code": "study_unavailable",
        "next_step": "Check analyst access and the approved closed export. Reconnect and retry.",
    }


class StudySession:
    def __init__(self, review: StudyReview):
        self.review = review
        self.approved = review.approved
        self.turn = None
        self.epoch = None

    def _grant(self):
        review = self.review
        pin = review.approved
        trial = review.analysis.trial
        if (
            pin != self.approved
            or not pin.caller.strip()
            or pin.caller in trial.protocol.scored.raters
            or review.authorize() != ("analyst", pin)
            or trial.protocol.fingerprint != pin.protocol
            or review.plan.fingerprint != pin.cue
            or pin.window not in (item.window for item in review.plan.windows)
        ):
            raise ValueError
        return pin.cue

    def _diagnostic(self):
        review = self.review
        cue = compare_cue(
            review.analysis,
            review.rows,
            review.plan,
            revision=review.revision,
            grant=self._grant,
            load=review.load,
        )
        case = next(
            c
            for group in (cue.detected, cue.missed, cue.abstained)
            for c in group.cases
            if c.window == review.approved.window
        )
        difference = cue.difference
        return {
            "metric": cue.metric_id,
            "event": cue.event_id,
            "unit": cue.unit,
            "sources": cue.sources,
            "sample": case.sample,
            "tick": case.tick,
            "seconds": str(case.seconds),
            "value": str(case.value),
            "detected_minus_missed": str(difference) if difference is not None else None,
            "limitation": cue.limitation,
        }

    def read(self, args):
        try:
            review = self.review
            initial = review.revision()
            if type(initial) is not int or initial < 0:
                raise ValueError
            self._grant()
            window = review.approved.window
            citation = window.model_dump()
            if args:
                if (
                    self.turn is None
                    or initial != self.epoch
                    or args != {"turn_ref": self.turn, "citation": citation}
                ):
                    raise ValueError
                data = {"exploratory": self._diagnostic()}
            else:
                try:
                    self._diagnostic()
                except ValueError:
                    citation = None
                self._grant()
                result = review.analysis.reopen(
                    approved_export=review.plan.export, identifications=review.rows
                )
                if result.endpoint != "identification":
                    raise ValueError
                data = {
                    "planned": {
                        "endpoint": result.endpoint,
                        "effect": result.effect,
                        "unit": "fraction correctly identified",
                        "sources": result.sources,
                        "raters": result.raters,
                        "responses": result.responses,
                        "weighting": "Multiple raters score each recording. Each recording contributes one average, regardless of repeats.",
                        "interval_95": list(result.interval_95),
                        "uncertainty": result.uncertainty,
                    },
                    "supported": ["closed_panel"],
                    "unsupported": [
                        "vote",
                        "individual_answers",
                        "open_trials",
                        "export",
                        "write_report",
                        "create_study",
                        "mine",
                        "ablate",
                        "audit",
                        "gate",
                        "study_feasibility",
                        "run_script",
                    ],
                }
                if citation is None:
                    data["unsupported"].append("cited_interval")
                    data["diagnostic"] = {
                        "status": "unavailable",
                        "code": "cue_unavailable",
                        "next_step": "Recheck the approved recording and interval before retrying.",
                    }
                else:
                    data["supported"].append("cited_interval")
            final = review.revision()
            if type(final) is not int or final != initial:
                raise ValueError
            self._grant()
            confirmed = review.revision()
            if type(confirmed) is not int or confirmed != initial or self.review is not review:
                raise ValueError
            if not args:
                self.turn = token_urlsafe() if citation else None
                self.epoch = initial
            if citation:
                data.update(turn_ref=self.turn, citation=citation)
            return {
                "schema": "study-analysis-v1",
                "status": "ready",
                "protocol": review.approved.protocol,
                **data,
            }
        except Exception:  # noqa: BLE001 - Host errors may contain private study answers.
            self.turn = None
            return unavailable()


async def serve(review: StudyReview):
    from mcp import stdio_server, types
    from mcp.server import Server

    session = StudySession(review)
    tool = types.Tool(
        name="study_analysis",
        description="Read the planned closed panel result without arguments. If offered, pass its turn_ref and citation together for the exploratory interval only. No votes, individual answers, exports or writes.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "turn_ref": {"type": "string"},
                "citation": WindowRef.model_json_schema(),
            },
        },
        annotations=types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )

    async def list_tools(ctx, params):
        visible = StudySession(review).read({})["status"] == "ready"
        return types.ListToolsResult(tools=[tool] if visible else [])

    async def call_tool(ctx, params):
        result = (
            session.read(params.arguments or {}) if params.name == tool.name else unavailable()
        )
        return types.CallToolResult(
            is_error=result["status"] != "ready",
            content=[types.TextContent(text=json.dumps(result))],
            structured_content=result,
        )

    server = Server("kinelab", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())
