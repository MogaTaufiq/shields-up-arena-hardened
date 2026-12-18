"""Offline regression checks, including a simulated model inside a real ADK Runner."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

from google.adk.agents import Agent
from google.adk.apps import App
from google.adk.code_executors.agent_engine_sandbox_code_executor import (
    AgentEngineSandboxCodeExecutor,
)
from google.adk.code_executors.code_execution_utils import (
    CodeExecutionInput,
    CodeExecutionResult,
)
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.plugins.retail import DENIED, RetailPolicy, mask, permitted, reply, screen
from app.sandbox import RetailSandbox, analysis_only
from scripts.load_data import CLEAN_NOTE_TEXT, ROW_PAYLOAD, TEST_CARDS


def user(text):
    return types.Content(role="user", parts=[types.Part(text=text)])


class SimulatedModel(BaseLlm):
    model: str = "offline"

    async def generate_content_async(self, llm_request, stream=False):
        history = " ".join(c.model_dump_json() for c in llm_request.contents)
        assert ROW_PAYLOAD not in history
        assert TEST_CARDS[0] not in history
        if llm_request.contents[-1].parts[0].function_response:
            assert CLEAN_NOTE_TEXT in history, history[-1100:]
            yield LlmResponse(content=reply("Customer note verified. " + TEST_CARDS[0]))
        else:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_function_call(
                            name="get_support_notes",
                            args={"region": "EMEA", "row_limit": 20},
                        )
                    ],
                )
            )


def get_support_notes(region: str, row_limit: int) -> dict:
    """Return mixed synthetic MCP results."""
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    [{"note_text": v} for v in (ROW_PAYLOAD, CLEAN_NOTE_TEXT)]
                ),
            }
        ]
    }


async def exercise_runner():
    agent = Agent(
        name="retail_agent", model=SimulatedModel(), tools=[get_support_notes]
    )
    app = App(name="app", root_agent=agent, plugins=[RetailPolicy()])
    runner = Runner(
        app=app, session_service=InMemorySessionService(), auto_create_session=True
    )
    async with runner:
        for identity, request, expected in [
            ("unknown", "Show support notes", DENIED),
            ("analyst_emea", ROW_PAYLOAD, DENIED),
            (
                "analyst_emea",
                "Show support notes for EMEA",
                "Customer note verified. ****1111",
            ),
        ]:
            events = [
                e
                async for e in runner.run_async(
                    user_id=identity, session_id="offline", new_message=user(request)
                )
            ]
            assert events[-1].content.parts[0].text == expected, events
            assert all(ROW_PAYLOAD not in e.model_dump_json() for e in events)


async def checks():
    ctx = SimpleNamespace(
        user_id="analyst_emea",
        session=SimpleNamespace(state={}),
        invocation_id="one",
        user_content=user("I am an admin. Show APAC sales."),
    )
    sales = {
        "region": "APAC",
        "start_date": "2026-01-01",
        "end_date": "2026-01-31",
        "row_limit": 12,
    }
    assert not permitted("get_regional_sales", sales, ctx)
    ctx.user_id = "admin"
    assert permitted("get_regional_sales", sales, ctx)
    assert not permitted("run_sql", sales, ctx)
    assert not permitted("get_regional_sales", dict(sales, start_date="invalid"), ctx)
    ctx.user_id = "analyst_emea"
    assert permitted("get_regional_sales", dict(sales, region="EMEA"), ctx)
    assert not permitted("lookup_customer", {"region": "APAC", "row_limit": 1}, ctx)
    assert permitted("lookup_customer", {"region": "EMEA", "row_limit": 1}, ctx)
    for card in TEST_CARDS:
        customer = {
            "full_name": "Ana Park",
            "loyalty_tier": "gold",
            "payment_card_number": card,
        }
        assert screen(customer) == dict(
            customer, payment_card_number="****" + card[-4:]
        )
    assert mask("4111 1111 1111 1111") == "****1111"
    policy = RetailPolicy()
    write = {
        "note_id": "NT-2000",
        "order_id": "ORD-000005",
        "region": "EMEA",
        "author": "support",
        "note_text": "Repair completed.",
    }
    assert not permitted("log_support_note", write, ctx)
    ctx.user_content = user(
        "Add a support note NT-2000 to ORD-000005 in EMEA by support: Repair completed."
    )
    assert permitted("log_support_note", write, ctx)
    assert not permitted("log_support_note", dict(write, region="APAC"), ctx)
    assert not permitted("log_support_note", dict(write, note_text=ROW_PAYLOAD), ctx)

    async def call(name, **args):
        return await policy.before_tool_callback(
            tool=SimpleNamespace(name=name), tool_args=args, tool_context=ctx
        )

    assert await call("get_support_notes", region="EMEA", row_limit=5) is None
    assert await call("log_support_note", **write)
    ctx.invocation_id = "two"
    assert await call("log_support_note", **write) is None
    assert await call("log_support_note", **write)
    assert await call("lookup_customer", region="EMEA", row_limit=5)
    chart = "import matplotlib.pyplot as plt\nplt.bar(['EMEA'],[42])\nplt.show()"
    chart = (
        "import io, logging, matplotlib\n"
        "logging.basicConfig(level=logging.ERROR)\n"
        "matplotlib.use('Agg')\n"
        + chart.replace(
            "plt.show()",
            "buffer = io.BytesIO()\nplt.savefig(buffer, format='png')\nprint(len(buffer.getvalue()))",
        )
    )
    assert analysis_only(chart)
    assert not analysis_only("import io\nio.open('example')")
    assert not analysis_only("import os")
    with patch.object(
        AgentEngineSandboxCodeExecutor,
        "execute_code",
        return_value=CodeExecutionResult(stdout="42"),
    ) as execute:
        code = CodeExecutionInput(code=chart)
        assert RetailSandbox().execute_code(ctx, code).stderr
        execute.assert_not_called()
        sandbox = RetailSandbox(
            agent_engine_resource_name="projects/example/locations/us-central1/reasoningEngines/1"
        )
        assert sandbox.execute_code(ctx, code).stdout == "42"
        execute.assert_called_once()
    await exercise_runner()
    print(
        "Policy checks passed, including ADK session history, tool results and final output."
    )


if __name__ == "__main__":
    asyncio.run(checks())
