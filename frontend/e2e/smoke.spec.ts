import { expect, test } from "@playwright/test";
import { expectGoodUi } from "./ui-rules";

// Template smoke test. Each project adds one browser test per UI acceptance criterion
// (test("AC1: ...")) and calls expectGoodUi(page) in the states it shows.
test("the home page renders and meets the UI rules @mobile", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expectGoodUi(page);
});
