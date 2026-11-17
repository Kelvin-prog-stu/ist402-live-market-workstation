# In-class Activity 3 · Ask the Decision API about the chart

Course prompt (Module VII, Assignment 4, In-class Activity 3 "Working with the Decision API"), given to the
coding agent on 2026-11-17 after the student chose the OpenAI Decisions API:

~~~text
Use the Decision API control to send a chart snapshot to an OpenAI model and
show its choice of long, short, or wait. The model
should assess the image rather than receiving the underlying candle data. The
result may also appear as a marker on the chart. Show how the parts connect in
an educational flowchart. This decision does not place a trade.
~~~

The activity's diagram defines the request used here: one user message with the chart PNG (`input_image`),
snapshot context (`input_json`: ticker, interval, `is_stale`, capture and candle timestamps, volume status) and
chart limitations (`input_text`); one `choice` question named `chart_signal` whose shared instructions inspect
the last two completed visible candles; choices `long`, `short`, `wait`. The label uses the probability whose
`value` matches the returned `choice`, or "unavailable". Refusals and failed requests stay distinct from WAIT.

The agent's results are recorded in `docs/verification.md` §11.
