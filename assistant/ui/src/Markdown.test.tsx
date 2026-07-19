import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { Markdown } from "./Markdown";

describe("Markdown", () => {
  it("renders inline and display formulas with KaTeX", () => {
    const html = renderToStaticMarkup(
      <Markdown content={"行内公式 $x^2$。\n\n$$\\sum_{i=1}^{n} i$$"} />,
    );

    expect(html).toContain("katex");
    expect(html).toContain("katex-display");
    expect(html).toContain("x");
  });
});
