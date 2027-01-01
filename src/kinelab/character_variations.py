"""Read bounded comparisons for one approved synthetic draft."""

from hashlib import sha256
from secrets import token_hex
from typing import get_args

from .character_cohort import Actor, Appearance, Clip, CohortPlan
from .character_library import CharacterLibrary
from .character_review import CharacterReview
from .character_studio import pose_stream
from .events import resolve_settings
from .pairing import Coverage
from .preview import _fingerprint
from .profile_proposals import Goal, ProposalContext, propose, request_proposals

GOALS = get_args(Goal.__value__)


def _context(review, result):
    project = review._project
    motion = project.plan
    profile = motion.intervals[0].profile
    frames = result["frames"]
    samples = result["motion"]["joints"][0]["samples"]
    ticks = [sample["tick"] for sample in samples]

    def clip(points):
        stream = pose_stream(motion, zip(ticks, points, strict=True))
        actor = Actor(character=profile.subject, rig=profile.rig, evaluation=stream)
        return Clip(
            source_id=profile.source_id, recording_id=profile.recording_id, lineup=(actor,)
        )

    def evaluate(plan, settings):
        if plan != motion:
            raise ValueError("stale_request")
        poses = []
        for tick, frame in zip(ticks, frames, strict=True):
            active = resolve_settings(profile, tick, settings)["active"]
            origin = tuple(frame["candidate"]["body"])
            points, _ = project.evaluate(tick, origin, {s.source: s.value for s in active})
            poses.append(points)
        return clip(poses)

    original = clip(frame["original"] for frame in frames)
    parent = clip(frame["draft"] for frame in frames)
    draft = result["draft"]
    inputs = {
        "split": "preview",
        "dataset_sha256": draft["source"],
        "evaluator_sha256": _fingerprint((motion.fingerprint, project.evaluation_revision)),
    }
    coverage = Coverage.model_validate(
        {**inputs, "schema": "coverage-v1", "windows": [profile.recording_id]}
    )
    baseline = Appearance(
        **inputs, appearance=_fingerprint(original.model_dump()), clips=(original,)
    )
    revised = Appearance(
        **inputs,
        appearance=_fingerprint((draft, parent.model_dump())),
        parent=baseline.appearance,
        clips=(parent,),
    )
    return ProposalContext(
        plan=CohortPlan(coverage=coverage, original=baseline.appearance, motions=(motion,)),
        original=baseline,
        parent=revised,
        settings=draft["settings"],
        parent_revision=sha256(review._approved).hexdigest(),
        grant=str(review._revision),
        evaluate=evaluate,
    )


class Variations:
    """Offer at most two goals on one connection. Never accept a client-supplied draft."""

    def __init__(self, review: CharacterReview):
        self.review = review
        self._results = {}
        self._refs = {}

    def _rank(self, result, goal, replay=None):
        if goal not in GOALS:
            raise ValueError("unsupported_goal")
        host = _context(self.review, result)
        request = request_proposals(
            host,
            _fingerprint((host.parent_revision, goal)),
            goal,
            max_candidates=8,
            max_evaluations=8,
        )
        if replay is not None and _fingerprint(replay) != _fingerprint(
            request.model_dump(mode="json")
        ):
            raise ValueError("stale_request")
        if goal not in self._results:
            reply = propose(host, request)
            if reply.status != "ranked":
                raise ValueError("incomplete")
            self._results[goal] = reply
            for candidate in reply.candidates:
                self._refs[token_hex(24)] = (reply, candidate)
        reply = self._results[goal]
        if reply.request != request:
            raise ValueError("stale_request")
        return reply

    def offline(self, goal, replay=None):
        review = self.review
        scope = review._connection, review._pending
        result = review._inspect(*scope, review._turn)
        reply = self._rank(result, goal, replay)
        if not review._authorized(*scope):
            raise ValueError("stale_request")
        return reply.model_dump_json()

    def read(self, connection, pending, *, turn_ref, draft_ref, **args):
        if not all(type(v) is str for v in (turn_ref, draft_ref, *args.values())):
            return {"status": "invalid_request"}
        try:
            review = self.review
            if draft_ref != review._ref:
                raise ValueError
            result = review._inspect(connection, pending, turn_ref)
            if args.keys() == {"goal"}:
                if args["goal"] not in GOALS:
                    return {"status": "invalid_request", "goals": list(GOALS)}
                reply = self._rank(result, args["goal"])
                data = {
                    "count": len(reply.candidates),
                    "evaluations": reply.evaluations,
                    "choices": [
                        {
                            "proposal_ref": ref,
                            "control": item.control,
                            "value": item.value,
                            "travel": item.travel,
                            "reason": item.reason,
                        }
                        for ref, (group, item) in self._refs.items()
                        if group is reply
                    ],
                    "limits": reply.request.limits,
                    "tie_rule": reply.request.tie_rule,
                    "next_step": "Inspect one proposal before making any change yourself.",
                }
            elif args.keys() == {"proposal_ref"}:
                reply, item = self._refs[args["proposal_ref"]]
                self._rank(result, reply.request.goal)
                data = {
                    "proposal_ref": args["proposal_ref"],
                    "settings": item.settings,
                    "parent_settings": reply.request.settings,
                    "measurements": [
                        {
                            "point": row.citation.point,
                            "side": row.citation.side,
                            "ticks": row.citation.ticks,
                            "original": row.original,
                            "parent": old.draft,
                            "proposed": row.draft,
                        }
                        for old, row in zip(
                            reply.parent.transitions, item.evidence.transitions, strict=True
                        )
                    ],
                }
            else:
                return {"status": "invalid_request"}
            if not review._authorized(connection, pending):
                raise ValueError
            return {
                "status": "ready",
                "turn_ref": turn_ref,
                "draft_ref": draft_ref,
                "source": result["draft"]["window"],
                "subject": reply.request.subject,
                "goal": reply.request.goal,
                "unit": reply.unit,
                "unknowns": reply.unknowns,
                "method": reply.request.method,
                "parent": reply.request.parent,
                "original": reply.request.original,
                **data,
            }
        except Exception:  # noqa: BLE001 - Do not publish host details.
            return {
                "status": "unavailable",
                "next_step": "Recheck the approved draft and ask again.",
            }


class KeptVersion:
    """Scope an optional comparison to one explicit, current Keep."""

    def __init__(self, review: CharacterReview, library: CharacterLibrary, grant, compare):
        self.review = review
        self.library = library
        self.grant = grant
        self.variations = Variations(review) if compare else None

    def describe(self, connection, pending, turn_ref):
        review = self.review
        if (
            self.grant is None
            or turn_ref != review._turn
            or not review._authorized(connection, pending)
        ):
            return None
        try:
            item = self.library.shared(self.grant)
        except ValueError:
            self.grant = None
            return None
        row = item.transition
        return {
            "draft_ref": review._ref,
            "subject": item.character,
            "original": item.original,
            "draft": row.citation.draft,
            "point": row.citation.point,
            "ticks": row.citation.ticks,
            "original_travel": row.original,
            "draft_travel": row.draft,
            "unit": row.unit,
            "can_compare": self.variations is not None,
        }

    def read(self, connection, pending, **args):
        scope = connection, pending, args["turn_ref"]
        if self.variations and self.describe(*scope):
            result = self.variations.read(connection, pending, **args)
            if self.describe(*scope):
                return result
        return {
            "status": "unavailable",
            "next_step": "Ask the owner to check the latest decision.",
        }


def current_versions(kept, connection, pending, turn):
    checked = [(item, item.describe(connection, pending, turn)) for item in kept]
    rows = []
    for item, row in checked:
        if row is None:
            continue
        try:
            # A later authorization callback may supersede an earlier decision.
            item.library.check_heads()
        except ValueError:
            item.grant = None
            continue
        rows.append(row)
    return rows
