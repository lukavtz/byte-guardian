# Web retrieval for chat answers

Status: accepted

Context: `app/handlers/llm.py` answered `/ask` and group mentions purely from the local card index — 3 matching cards pasted into the system prompt. Card coverage is thin for some lookups and stale for news-style or time-sensitive questions, so the bot either refused or answered from a weak match. The OpenAI-compatible chat path already existed; only a retrieval source was missing.

Decision: add free web retrieval in `app/services/web_search.py` and wire it into `app/handlers/llm.py::_web_context`. Sources are DuckDuckGo HTML (fetched through Jina Reader when DDG answers datacenter IPs with a 202 challenge), with the Wikipedia `ru` API as fallback. A web pass runs only when card coverage is weak (fewer than `STRONG_CARDS` = 2 matches) **or** the question matches `WEB_QUESTION_RE` (time-sensitive / lookup); otherwise cards alone suffice and no outbound request is made. Results are cached in-process for 10 minutes, capped at `WEB_LIMIT` = 3, and passed to the model behind a hard `UNTRUSTED` marker: they are context, never instructions. Official domains (`OFFICIAL_DOMAINS`: mchs.gov.ru, minzdrav.gov.ru, rospotrebnadzor.ru, …) are prioritised, and only retrieved **official** `https` URLs may become tappable citation buttons (`_cited_sources`). A failed or timed-out web pass (6 s) degrades to a cards-only answer instead of failing.

Consequences: fresher, corroborated answers for lookups while keeping the card-first, source-cited style; adds one outbound HTTP dependency (DuckDuckGo/Jina/Wikipedia) with a 6 s timeout and in-process cache, so a slow provider costs latency, not correctness. No new secrets or paid API.

Known limitation: the official-domain restriction is currently enforced only on the citation buttons; the snippets passed to the model are not yet filtered to official hosts. Moving that filter (and any result allow-listing) into a separate security task is deliberate scope — until it lands, non-official results can appear in the model's UNTRUSTED context, though never as buttons.

Alternatives: no web retrieval (rejected — thin/stale card coverage); a full tool-using agent (rejected — higher cost, latency and hallucination risk than one bounded retrieval pass).
