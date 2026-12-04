# Part 4.3 · AI-Assisted Automated Trading and Interaction (assignment text)

Given to the coding agent on 2026-12-01 with the instruction "complete this". The detailed course prompts are
10 (decision API), 10A (ask about a chart screenshot), 11 (second-agent review), 12 (apply a reviewed decision to the
paper account), 13 (discuss a recorded decision by voice) and 14 (one-command SmokeTest), saved in this folder.

Choices made with the student during the session: the chat agent moved from Claude to the OpenAI Responses API
(the Anthropic account had no credit; one OpenAI key now serves decisions, chat and voice).

~~~text
Outcome: an integrated AI-assisted trading bot with text, vision, and live audio.

* Decision API. Build an application endpoint that asks an AI model for a trading decision, such as buy, sell, or
  hold. Supply relevant market observations, indicators, and simulated-account context. Explain the information
  sent, the response received, and the application checks applied before the response can cause a simulated action.
* Automated trading bot. Connect the decision API to the trading simulation so that the application can act on
  checked decisions automatically. Explain how the SMA crossover and AI decision work together. Show the decision,
  its explanation, the action taken or skipped, and the resulting account state.
* AI-assisted interaction. Include a chatbot grounded in the workstation's data and simulated activity, a
  vision-language model that receives and interprets chart imagery, and two-way real-time speech through a live
  API. These capabilities are required; students may choose whether they share a provider or model. Explain the
  context each receives and how its response helps the user understand the workstation.

Demonstrate the complete path from market data and indicators to a checked model decision and simulated outcome.
Test invalid model responses, unavailable services, and audio-session failure; distinguish mocked checks from
live-provider observations. Demonstrate the live model and audio integrations. Update the project documents, verify
a clean checkout, and record the demonstration and process screencast. All trading must remain simulated.

Submission: upload only report.md to Canvas for Assignment 4, Part 3 (report with links to supporting documents and
evidence, the repository URL and the submitted commit, and an accessible 30-60 s video that also serves as the
combined demonstration and process screencast; the detailed process account goes in the report and evidence log).
~~~

Results: `docs/verification.md` §16; report: `report.md`.
