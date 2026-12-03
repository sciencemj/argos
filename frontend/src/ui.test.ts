import { expect, test } from "vitest";
import { btn } from "./ui";

test("buttons never wrap or shrink (no '내려받/기')", () => {
  for (const cls of Object.values(btn)) {
    expect(cls).toContain("whitespace-nowrap");
    expect(cls).toContain("shrink-0");
  }
});
