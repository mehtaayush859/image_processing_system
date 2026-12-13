"""Web agent routes (M12): start a task, watch it, approve or deny each side effect, download what
it made. Browser sessions only (cookie, CSRF and Origin checks; an API key gets 403, D68).

Every reply comes from ``AgentRuns`` views, which are scoped to the caller's owner: another
user's run is 404. The answer and the pending arguments originate with the model, so clients
must show them as text.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from sightguard.agent.runs import AgentRuns, RunView
from sightguard.api.rest.deps import (
    CONTENT_HEADERS,
    TRANSPORT,
    BrowserSession,
    client_ip,
    image_service,
)
from sightguard.api.rest.schemas import (
    AgentOutputOut,
    AgentRunIn,
    AgentRunListOut,
    AgentRunOut,
    AgentStepOut,
    DecisionIn,
    PendingCallOut,
)
from sightguard.assets import Caller
from sightguard.errors import ErrorCode, SightGuardError


def _runs(request: Request) -> AgentRuns:
    runs = image_service(request).agent
    if runs is None:  # pragma: no cover  (routes are added only when the agent exists)
        raise SightGuardError(ErrorCode.UNAVAILABLE, "the agent is not available")
    return runs


def _caller(request: Request, session: BrowserSession) -> Caller:
    return Caller(session.principal, TRANSPORT, client_ip(request))


def run_out(view: RunView) -> AgentRunOut:
    pending = view.pending
    return AgentRunOut(
        id=view.id,
        status=view.status.value,
        stop_reason=view.stop_reason,
        created_at=view.created_at,
        steps=[
            AgentStepOut(tool=s.tool, outcome=s.outcome, asset_id=s.asset_id) for s in view.steps
        ],
        pending=None
        if pending is None
        else PendingCallOut(
            call_id=pending.call_id,
            tool=pending.tool,
            arguments=pending.arguments,
            asset_id=pending.asset_id,
            expires_at=pending.expires_at,
        ),
        answer=view.answer,
        citations=list(view.citations),
        outputs=[
            AgentOutputOut(n=o.n, tool=o.tool, asset_id=o.asset_id, width=o.width, height=o.height)
            for o in view.outputs
        ],
    )


def agent_routes(v1: APIRouter) -> None:
    @v1.get("/agent/runs", response_model=AgentRunListOut, tags=["agent"])
    def list_runs(request: Request, session: BrowserSession) -> AgentRunListOut:
        """Whether the agent is enabled, and your recent runs (an active one first to resume)."""
        runs = _runs(request)
        items = [run_out(v) for v in runs.recent(_caller(request, session))]
        return AgentRunListOut(enabled=runs.enabled, items=items)

    @v1.post("/agent/runs", status_code=202, response_model=AgentRunOut, tags=["agent"])
    def start_run(request: Request, session: BrowserSession, body: AgentRunIn) -> AgentRunOut:
        """Start a task; it runs in the background (poll `GET /v1/agent/runs/{id}`). 409
        `conflict` while you have a run in progress, 503 `busy` at capacity, 503 `unavailable`
        without a language model."""
        return run_out(_runs(request).create(_caller(request, session), body.task))

    @v1.get("/agent/runs/{run_id}", response_model=AgentRunOut, tags=["agent"])
    def get_run(request: Request, session: BrowserSession, run_id: str) -> AgentRunOut:
        """A run. Steps, answer and outputs are kept for 15 minutes after it ends; after that,
        only its status."""
        return run_out(_runs(request).get(_caller(request, session), run_id))

    @v1.post(
        "/agent/runs/{run_id}/approve", status_code=202, response_model=AgentRunOut, tags=["agent"]
    )
    def approve(
        request: Request, session: BrowserSession, run_id: str, body: DecisionIn
    ) -> AgentRunOut:
        """Run the pending call, exactly as shown. 409 `conflict` if `call_id` is not the one
        pending (already answered, replaced or expired)."""
        runs = _runs(request)
        return run_out(runs.decide(_caller(request, session), run_id, body.call_id, approve=True))

    @v1.post(
        "/agent/runs/{run_id}/deny", status_code=202, response_model=AgentRunOut, tags=["agent"]
    )
    def deny(
        request: Request, session: BrowserSession, run_id: str, body: DecisionIn
    ) -> AgentRunOut:
        """Refuse the pending call; the agent is told and continues without it."""
        runs = _runs(request)
        return run_out(runs.decide(_caller(request, session), run_id, body.call_id, approve=False))

    @v1.get(
        "/agent/runs/{run_id}/outputs/{n}",
        response_class=Response,
        responses={200: {"content": {"image/png": {}}}},
        tags=["agent"],
    )
    def get_output(request: Request, session: BrowserSession, run_id: str, n: int) -> Response:
        """An image the run made, as a download, while the run is held in memory."""
        image = _runs(request).output(_caller(request, session), run_id, n)
        headers = {
            **CONTENT_HEADERS,
            "Content-Disposition": f'attachment; filename="agent-output-{n}.png"',
        }
        return Response(image.data, media_type="image/png", headers=headers)
