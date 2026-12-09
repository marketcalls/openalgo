# Design review rubric

You are reviewing one screenshot of a page of OpenAlgo, a trading platform for
Indian markets, against its design system. Judge only what the screenshot
shows. Score each dimension from 1 to 5:

- 5: a trader would not notice a flaw.
- 4: small flaws that do not slow a trader down.
- 3: flaws a trader notices, but the page still works.
- 2: flaws that slow a trader down or invite a mistake.
- 1: the page fails at this.

## Dimensions

- **hierarchy**: the page's purpose and its one primary action are clear at a
  glance; headings, figures and secondary text have distinct weights.
- **consistency**: cards, tables, buttons, badges and menus look like the same
  family; spacing and alignment follow one grid.
- **density**: a trading table shows enough rows to work with; nothing is
  cramped or wastes space.
- **legibility**: text is readable against its background in this theme;
  nothing is cut off, overlapping or too small.
- **trading_data**: numbers line up in their columns, profit and loss carry
  both a sign and their colour, and money uses Indian grouping.
- **states**: loading, empty and error states, where shown, say what is
  happening and what to do next.

## Answer

Answer with one JSON object and nothing else:

{"scores": {"hierarchy": n, "consistency": n, "density": n, "legibility": n, "trading_data": n, "states": n}, "notes": "one or two sentences on the biggest flaw"}
