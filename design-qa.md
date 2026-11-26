# Design QA — StudyForge chatbot rebuild

## Source truth

- Reference: the black, minimalist StudyForge chatbot mockup embedded in the user's
  message, showing narrow left navigation, a dominant conversation, bottom composer, and
  optional right-side document area.
- Availability: visible in the conversation, but not available to the local QA runtime as
  an image file. The attachment directory contains only `Pasted text.txt`.
- Consequence: a formal combined source/implementation pixel comparison could not be
  produced. This is the only design-QA blocking condition.

## Implemented visual direction

- Black/navy surface, fine gray borders, small purple StudyForge mark, restrained type.
- 198 px desktop navigation with New Chat, Library, search, recent chats, Student Jobs,
  and Settings.
- Dominant uncluttered chat with compact user bubbles, readable assistant Markdown,
  bottom composer, `+` attachment, and icon Send button.
- Optional 390 px right preview at desktop; overlay at tablet/phone widths.
- No course dashboard, learning cards, quiz controls, French assistant, debug labels, or
  forced lesson controls in primary navigation.

## Evidence reviewed

Desktop, three-panel preview, jobs, tablet (768×1024), and mobile (390×844) browser
captures were reviewed during implementation. Those generated screenshots were
permanently removed in the final storage cleanup and are not part of the retained tree.

## Findings and fixes

- P1: the optional preview initially occupied a second grid row instead of the right
  column. Fixed by defining an explicit third auto-sized column and fixed grid row.
- P1: the global `frame-ancestors 'none'` CSP blocked the app's own PDF preview. Fixed by
  allowing only same-origin framing on private document-file responses.
- P2: no horizontal overflow was observed at 768 or 390 px. Composer/send remained fully
  inside the viewport; navigation became a drawer; assistant actions remained available.
- Console after reload and page-2 preview: zero errors, zero warnings.

## Severity after correction

- P0: none observed.
- P1: none remaining in reviewed implementation views.
- P2: no blocking visual issue observed.

## Final result

**blocked for formal fidelity comparison only** — independent desktop/tablet/mobile
implementation review passes, but pixel-level source comparison requires the original
mockup as a local image file.
