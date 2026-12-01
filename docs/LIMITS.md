# Privacy pipeline limits

Cloakroom uses local pseudonymization to reduce disclosure in tool responses. A
handle can reveal that the same value appeared more than once. Context,
unmatched text, and combinations of visible fields can still identify a person.
Treat cloaked records as sensitive.

## Text detection

The pipeline uses configured field rules, exact and normalized gazetteer
matches, bounded pattern matching, and an output tripwire. Names and identifiers
that are absent from these sources or appear in unsupported forms may pass
through. The pipeline does not infer every reference to a person from context.

## Content handling

Unsupported media, binary data, and unsafe inline data are withheld subject to
the content policy. This includes content the pipeline cannot inspect as text.
The pipeline does not extract text from images or decode arbitrary encodings.

Untrusted text may contain literal handle-shaped strings, links, or markup.
The escaping helpers are intended for trusted composition before publication.
The presence of a helper alone does not establish end-to-end host enforcement.
Hosts can still render content differently and should use inert text for
untrusted content.

## Vault and approval boundaries

A withheld result must not issue a handle or publish a partial mapping. Only
the local approval channel may show hydrated arguments. Hydration for dispatch
requires the exact reviewed payload and session context. These properties
depend on the connected vault, ledger, and transport adapters.

Keep original values out of logs and telemetry. Use synthetic inputs when
reporting unexpected results.
