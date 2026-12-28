# 0001. One engine, three doors, and parts as code

## Context

The same workshop has to serve a person in a browser, an assistant that already has its own model, and someone at a terminal. Each user pays for their own AI, or uses none.

## Decision

- **A part is a script, not a mesh.** It declares its adjustable measurements, builds one solid and states what that solid must measure. Moving a slider rebuilds the script with other values, without an AI.
- **The engine knows nothing about AI.** `workshop.py` takes a script and returns a measured part. `designer.py` is one client of it: it asks a model for the script and sends the report back.
- **The web page and the MCP server are thin.** Over MCP the assistant is the model, so partsmith holds no key and calls no service.
- **The user brings the key.** It arrives in a header with each request, lives in memory while it is used and is not stored. The address of the local model is set by whoever runs the server, never by a request: otherwise an open page could be used to reach machines inside its network.
- **`PARAMS` is read without running the script**, as a literal, so a page can show its controls before trusting anything.

## Consequences

A correction made for the web reaches the assistant too. In exchange, the script contract is a public interface: changing it breaks the parts people have kept.
