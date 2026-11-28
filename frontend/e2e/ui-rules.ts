// Shared UI/UX checks for browser tests. Every helper fails with a readable list of
// offending elements so the factory's fix stage knows exactly what to change.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Locator, type Page } from "@playwright/test";

const INTERACTIVE =
  'button, input:not([type="hidden"]), select, textarea, [role="button"], [role="combobox"], [role="checkbox"], [role="switch"], [role="tab"], [role="menuitem"]';

/** No serious or critical WCAG 2.1 A/AA violation (axe-core). */
export async function expectAccessible(page: Page, include?: string) {
  let builder = new AxeBuilder({ page }).withTags([
    "wcag2a",
    "wcag2aa",
    "wcag21a",
    "wcag21aa",
  ]);
  if (include) builder = builder.include(include);
  const { violations } = await builder.analyze();
  const blocking = violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map(
      (v) =>
        `${v.id} (${v.impact}): ${v.help} -> ${v.nodes
          .slice(0, 3)
          .map((n) => n.target.join(" "))
          .join(" | ")}`,
    );
  expect(blocking, "accessibility violations").toEqual([]);
}

/** Visible controls, optionally only inside `scope` (a CSS selector, e.g. "header"). */
const controls = (page: Page, scope?: string) =>
  scope ? page.locator(scope).locator(INTERACTIVE) : page.locator(INTERACTIVE);

/** Every visible control comes from the design system (shadcn/ui sets data-slot). */
export async function expectDesignSystemControls(page: Page, scope?: string) {
  const offenders = await controls(page, scope).evaluateAll((els) =>
    els
      .filter((el) => {
        const box = (el as HTMLElement).getBoundingClientRect();
        return box.width > 0 && box.height > 0 && !el.closest("[data-slot]");
      })
      .map((el) => el.outerHTML.slice(0, 120)),
  );
  expect(offenders, "controls not built from src/components/ui").toEqual([]);
}

/** No two visible elements matching the selectors overlap (nested elements excluded). */
export async function expectNoOverlap(
  page: Page,
  selectors: string[],
  tolerancePx = 1,
) {
  const overlaps = await page.evaluate(
    ({ selectors, tolerancePx }) => {
      const els = selectors
        .flatMap((s) => Array.from(document.querySelectorAll<HTMLElement>(s)))
        .filter((el, i, all) => all.indexOf(el) === i)
        .filter((el) => el.getBoundingClientRect().width > 0);
      const label = (el: HTMLElement) =>
        `${el.tagName.toLowerCase()}${el.getAttribute("aria-label") ? `[${el.getAttribute("aria-label")}]` : ""}"${(el.textContent ?? "").trim().slice(0, 30)}"`;
      const found: string[] = [];
      for (let i = 0; i < els.length; i++) {
        for (let j = i + 1; j < els.length; j++) {
          const a = els[i];
          const b = els[j];
          if (a.contains(b) || b.contains(a)) continue;
          const r = a.getBoundingClientRect();
          const q = b.getBoundingClientRect();
          const w = Math.min(r.right, q.right) - Math.max(r.left, q.left);
          const h = Math.min(r.bottom, q.bottom) - Math.max(r.top, q.top);
          if (w > tolerancePx && h > tolerancePx)
            found.push(`${label(a)} overlaps ${label(b)}`);
        }
      }
      return found;
    },
    { selectors, tolerancePx },
  );
  expect(overlaps, "overlapping elements").toEqual([]);
}

/** The page never scrolls sideways (check it on the mobile project too). */
export async function expectNoHorizontalScroll(page: Page) {
  const { scroll, client } = await page.evaluate(() => ({
    scroll: document.documentElement.scrollWidth,
    client: document.documentElement.clientWidth,
  }));
  expect(scroll, "horizontal scroll").toBeLessThanOrEqual(client);
}

/** Visible controls are at least `min` px in both directions (WCAG 2.5.8 target size). */
export async function expectTargetSize(page: Page, min = 24, scope?: string) {
  const small = await controls(page, scope).evaluateAll(
    (els, min) =>
      els
        .map((el) => ({ el, r: el.getBoundingClientRect() }))
        .filter(
          ({ r }) =>
            r.width > 0 && r.height > 0 && (r.width < min || r.height < min),
        )
        .map(
          ({ el, r }) =>
            `${el.outerHTML.slice(0, 80)} is ${Math.round(r.width)}x${Math.round(r.height)}`,
        ),
    min,
  );
  expect(small, `controls smaller than ${min}px`).toEqual([]);
}

/** Hovering keeps the given CSS property (e.g. a colour swatch stays its colour). */
export async function expectHoverKeeps(
  locator: Locator,
  property = "background-color",
) {
  const read = () =>
    locator.evaluate(
      (el, p) => getComputedStyle(el).getPropertyValue(p),
      property,
    );
  const before = await read();
  await locator.hover();
  expect(await read(), `${property} changed on hover`).toBe(before);
}

/** The element is entirely inside the window (e.g. a popover is not cut off at the edge). */
export async function expectInViewport(locator: Locator) {
  const box = await locator.boundingBox();
  const size = locator.page().viewportSize();
  expect(box, "element is not visible").not.toBeNull();
  if (!box || !size) return;
  const outside = [
    box.x < 0 && `left by ${Math.round(-box.x)}px`,
    box.y < 0 && `top by ${Math.round(-box.y)}px`,
    box.x + box.width > size.width &&
      `right by ${Math.round(box.x + box.width - size.width)}px`,
    box.y + box.height > size.height &&
      `bottom by ${Math.round(box.y + box.height - size.height)}px`,
  ].filter(Boolean);
  expect(outside, "element cut off at the window edge").toEqual([]);
}

/**
 * All generic checks for the current page state, in one call. Pass `scope` (a CSS selector)
 * to check only one area, e.g. while the rest of a screen is still being migrated.
 */
export async function expectGoodUi(page: Page, scope?: string) {
  await expectDesignSystemControls(page, scope);
  await expectAccessible(page, scope);
  if (!scope) await expectNoHorizontalScroll(page);
  await expectTargetSize(page, 24, scope);
}
