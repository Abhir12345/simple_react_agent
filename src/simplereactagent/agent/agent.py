from __future__ import annotations

import json
import os
from urllib.parse import urlparse

import anthropic
from dotenv import load_dotenv

from simplereactagent.tools.pubmed_tools import run_tool
from simplereactagent.utilities.utility import TOOLS, system_prompt

load_dotenv()


DEFAULT_BASE_URL = "https://openrouter.ai/api"
DEFAULT_MODEL = "nvidia/nemotron-3.5-lightning:free"


def build_client() -> anthropic.Anthropic:
    """Create an Anthropic-SDK client pointed at OpenRouter.

    OpenRouter expects `Authorization: Bearer <key>`, which the SDK sends when
    the key is passed as `auth_token` (not `api_key`, which uses `x-api-key`).
    """
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is not set (check your .env file).")

    base_url = os.environ.get("OPENROUTER_BASE_URL") or DEFAULT_BASE_URL
    return anthropic.Anthropic(api_key=None, auth_token=key, base_url=base_url)


class ConsoleDisplay:
    """Prints the agent's progress. Swap in your own object (web UI, logger,
    websocket) that implements the same four methods."""

    def step(self, n: int) -> None:
        print(f"\n--- Step {n} ---")

    def text(self, chunk: str) -> None:
        print(chunk, end="", flush=True)

    def tool_call(self, name: str, args: dict) -> None:
        print(f"\n[Action] {name}({json.dumps(args)})")

    def observation(self, output, limit: int = 300) -> None:
        rendered = json.dumps(output)
        if len(rendered) > limit:
            rendered = f"{rendered[:limit]}... [{len(rendered) - limit} more chars]"
        print(f"[Observation] {rendered}")


class PubMedAgent:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        question: str = "",
        max_iterations: int = 10,
        client: anthropic.Anthropic | None = None,
    ):
        self.model = model
        self.question = question
        self.max_iterations = max_iterations
        self.client = client or build_client()

    def run_agent(self, display: ConsoleDisplay | None = None) -> str:
        if not self.question.strip():
            raise ValueError("Provide a non-empty question.")

        display = display or ConsoleDisplay()
        messages = [{"role": "user", "content": self.question}]

        for step in range(1, self.max_iterations + 1):
            display.step(step)

            # Text emitted before a tool call is the model's visible "Thought".
            with self.client.messages.stream(
                model=self.model,
                max_tokens=4096,
                system=system_prompt,
                tools=TOOLS,
                messages=messages,
            ) as stream:
                for chunk in stream.text_stream:
                    display.text(chunk)
                response = stream.get_final_message()

            messages.append({"role": "assistant", "content": response.content})

            # No tool requested -> the model has given its final answer.
            if response.stop_reason != "tool_use":
                return "".join(b.text for b in response.content if b.type == "text")

            # Execute every requested tool call and feed the observations back.
            tool_results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue

                display.tool_call(block.name, block.input)
                output = run_tool(block.name, **block.input)
                display.observation(output)

                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(output),
                        "is_error": isinstance(output, dict) and "error" in output,
                    }
                )

            messages.append({"role": "user", "content": tool_results})

        return "Stopped: reached the iteration limit without a final answer."


if __name__ == "__main__":
    agent = PubMedAgent(
        question="What does recent research say about sleep deprivation and working memory?"
    )
    answer = agent.run_agent()  # already streamed to the console as it was generated
