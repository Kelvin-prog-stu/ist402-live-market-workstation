# In-class Activity 4 · Building an agent in the trading app (BabyBot)

Course activity (Module VII, Assignment 4, In-class Activity 4), given to the coding agent on 2026-11-19 with the
instruction "create and implement all of this". The course text uses the OpenAI Agents SDK; **the student chose
Claude for BabyBot's chat model** (decision recorded below). The Decision API behind `assess_chart` stays the
OpenAI `POST /v1/decisions` flow from Activity 3.

## SDK installation prompt (course text, adapted)

~~~text
Prepare this application's Python backend to use openai-agents==0.24.0
and openai==3.52.0. Perform the setup for me using CHECK, TAKE ACTION,
and VERIFY. Run the commands yourself and report their results.
(... CHECK / TAKE ACTION / VERIFY as in the activity ...)
~~~

CHECK found that `openai-agents==0.24.0` requires `websockets<17` and would downgrade `websockets` 17.4 → 16.1.1
(the live Yahoo stream's transport) and `openai` 3.53.0 → 3.52.0. The student then chose Claude for the chat
model; approved install: `anthropic==2.10.0` (+ `docstring_parser==0.18.0`), no downgrades.

## 1. Tool registration (bracketed fields filled in)

~~~text
Add a read-only agent to this application's Python backend using the installed
SDK. Reuse the existing rule lookup and Decision API functions. Expose them as
function tools and register them with the agent. Choose names that fit this
application; do not duplicate the underlying application logic.

Use these tool descriptions:
Rule lookup: read and explain the workstation's current LONG, SHORT and WAIT
rules whenever the user asks what a choice means, which conditions apply or how
the app decides; it never looks at the chart and never runs an assessment.
Chart assessment: request a new Decision API assessment of the chart on screen
only when the user clearly asks to assess, analyse or run a decision on the
current chart, or to compare a new assessment with an earlier one.

Capture the chart in the browser and bind that snapshot to the backend request.
Keep API credentials on the backend.
Return the actual tool results, including errors. (... verify ...)
~~~

## 2. Chat interface integration (bracketed field filled in)

~~~text
Add a chat panel to this workstation and connect it to the backend SDK agent.
(...)
Add this instruction to the assistant:
For an unclear request such as "Should I wait?", "What should I do?" or "Is this
good?", call no tool. Ask one short clarifying question offering both options:
explain what WAIT means in this app, or run a new assessment of the chart on
screen. The user's reply is the next message in the same conversation.
(... tool record, consistency with the chart result, stale-response guard, checks ...)
~~~

## 3. Conversation history and follow-up requests

Course text unchanged (compare with an earlier assessment of the same ticker and data mode; New chat; explain
storage; test the three questions in one conversation; screenshots; New chat check).

Results: `docs/verification.md` §13.
