import { expect, test, type Page } from "@playwright/test";
import path from "node:path";
import { fileURLToPath } from "node:url";

const samples = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../samples");

// Every test fails on a console error or an uncaught page error.
let errors: string[] = [];
test.beforeEach(async ({ page }) => {
  errors = [];
  page.on("console", (msg) => msg.type() === "error" && errors.push(msg.text()));
  page.on("pageerror", (err) => errors.push(err.message));
});
test.afterEach(() => expect(errors, errors.join("\n")).toEqual([]));

async function signIn(page: Page) {
  await page.goto("/");
  await page.getByLabel("Email").fill("demo@docflow.ai");
  await page.getByLabel("Password").fill("demo12345");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

async function uploadSample(page: Page, name: string) {
  await page.locator('input[type="file"]').setInputFiles(path.join(samples, name));
  const row = page.locator(".doc-row", { hasText: name }).first();
  await expect(row.locator(".status")).toHaveText("Ready", { timeout: 30_000 });
  return row;
}

test("upload a document, read its report and download it", async ({ page }) => {
  await signIn(page);
  const row = await uploadSample(page, "northwind-invoice.pdf");
  await row.click();
  await expect(page.getByRole("heading", { name: "Executive summary" })).toBeVisible();
  await expect(page.locator(".step.completed")).toHaveCount(7);
  await expect(page.getByRole("region", { name: "Automatic checks" })).toContainText("Line items add up");
  // All seven steps sit on one row on desktop.
  const tops = await page.locator(".pipeline .step").evaluateAll((els) => new Set(els.map((e) => Math.round(e.getBoundingClientRect().top))).size);
  if ((page.viewportSize()?.width ?? 0) >= 1024) expect(tops).toBe(1);
  await page.getByRole("button", { name: "Structured data" }).click();
  await expect(page.getByText("$7,506.00").first()).toBeVisible();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Word" }).click();
  expect((await download).suggestedFilename()).toBe("northwind-invoice-report.docx");
});

test("ask a question with a cited answer, then a follow-up", async ({ page }) => {
  await signIn(page);
  await uploadSample(page, "q4-marketing-review-notes.txt");
  await page.getByRole("button", { name: "Ask documents" }).click();
  await page.getByLabel("Question").fill("What paid media budget was proposed for Q1 2027?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const answer = page.locator(".answer").first();
  await expect(answer).toContainText("45,000");
  await expect(answer.getByRole("heading", { name: "Sources" })).toBeVisible();
  await page.getByLabel("Question").fill("Who must send the revised media plan?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.locator(".answer")).toHaveCount(2);
  await expect(page.locator(".answer").first()).toContainText("Priya");
  await expect(page.getByRole("button", { name: "New conversation" })).toBeVisible();
});

test("compare two documents", async ({ page }) => {
  await signIn(page);
  await uploadSample(page, "northwind-invoice.pdf");
  await uploadSample(page, "master-services-agreement.docx");
  await page.getByRole("button", { name: "Compare" }).click();
  await page.getByLabel("Document A").selectOption({ label: "northwind-invoice.pdf" });
  await page.getByLabel("Document B").selectOption({ label: "master-services-agreement.docx" });
  await page.getByRole("button", { name: "Compare", exact: true }).last().click();
  await expect(page.locator(".compare-table tbody tr").first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Summary" })).toBeVisible();
});

test("page has no horizontal overflow", async ({ page }) => {
  await signIn(page);
  for (const tab of ["Documents", "Ask documents", "Compare", "Usage & cost"]) {
    await page.getByRole("button", { name: tab, exact: true }).click();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow, `${tab} overflows by ${overflow}px`).toBeLessThanOrEqual(0);
  }
});

test("a citation opens its source passage", async ({ page }) => {
  await signIn(page);
  await uploadSample(page, "q4-marketing-review-notes.txt");
  await page.getByRole("button", { name: "Ask documents" }).click();
  await page.getByLabel("Question").fill("What paid media budget was proposed for Q1 2027?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const answer = page.locator(".answer").first();
  await expect(answer).toContainText("45,000");
  const ref = answer.getByRole("button", { name: "Source 1" }).first();
  await ref.click();
  const panel = page.getByRole("dialog", { name: /q4-marketing-review-notes\.txt/ });
  await expect(panel).toBeVisible();
  await expect(panel.locator("mark")).toContainText("45,000");
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await expect(ref).toBeFocused();
});

test("keyboard focus stays inside the passage panel", async ({ page }) => {
  await signIn(page);
  await uploadSample(page, "northwind-invoice.pdf");
  await page.getByRole("button", { name: "Ask documents" }).click();
  await page.getByLabel("Question").fill("What is the total amount due on the invoice?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const answer = page.locator(".answer").first();
  await expect(answer).toContainText("7,506.00");
  await answer.getByRole("button", { name: "Source 1", exact: true }).first().click();
  const panel = page.getByRole("dialog", { name: /northwind-invoice\.pdf/ });
  await expect(panel).toBeVisible();
  const focusInPanel = () => page.evaluate(() => !!document.activeElement?.closest("dialog, [role=dialog]"));
  // Moving to another passage keeps focus on a control in the panel, also at the last passage.
  await panel.getByRole("button", { name: "Next passage" }).focus();
  await page.keyboard.press("Enter");
  await expect(panel).toContainText(/Passage 2 of/);
  expect(await focusInPanel()).toBe(true);
  // Tab never reaches the page behind the panel. (A modal dialog may pass focus to the browser's own toolbar, which
  // the page sees as <body>; the page's own controls stay inert.)
  const focusBehind = () => page.evaluate(() => {
    const el = document.activeElement;
    return !!el && el !== document.body && !el.closest("dialog, [role=dialog]");
  });
  for (let i = 0; i < 8; i++) {
    await page.keyboard.press("Tab");
    expect(await focusBehind()).toBe(false);
  }
});
