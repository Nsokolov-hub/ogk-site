import { expect, test } from '@playwright/test';

const origin = 'https://www.ogk-chem.ru';
const category = '/catalog/reference-standards/';

test('У фильтров нет hreflang; языковые альтернативы пагинации совпадают с canonical', async ({ page }) => {
  await page.goto(`${category}?brand=edqm`);
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute('href', `${origin}${category}`);
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute('content', /noindex/);
  await expect(page.locator('link[rel="alternate"][hreflang]')).toHaveCount(0);

  for (const localePrefix of ['', '/en']) {
    await page.goto(`${localePrefix}${category}?page=2`);
    await expect(page.locator('link[rel="canonical"]')).toHaveAttribute('href', `${origin}${localePrefix}${category}?page=2`);
    await expect(page.locator('link[rel="alternate"][hreflang="ru"]')).toHaveAttribute('href', `${origin}${category}?page=2`);
    await expect(page.locator('link[rel="alternate"][hreflang="en"]')).toHaveAttribute('href', `${origin}/en${category}?page=2`);
    await expect(page.locator('link[rel="alternate"][hreflang="x-default"]')).toHaveAttribute('href', `${origin}${category}?page=2`);
  }
});

test('Sitemap разделов и нумерованные файлы: индекс доступен, неверные номера возвращают 404', async ({ request }) => {
  const index = await request.get('/sitemap.xml');
  expect(index.ok()).toBe(true);
  const body = await index.text();
  expect(body).toContain(`${origin}/sitemaps/catalog.xml`);
  const numbered = [...body.matchAll(/\/sitemaps\/products-(\d+)\.xml/g)].map((match) => Number(match[1]));
  expect(numbered).toContain(1);

  for (const path of ['/sitemaps/catalog.xml', '/sitemaps/products-1.xml']) {
    const response = await request.get(path);
    expect(response.ok()).toBe(true);
    expect(response.headers()['content-type']).toContain('xml');
    expect(await response.text()).toContain('<urlset');
  }

  const absent = Math.max(...numbered) + 1;
  for (const path of [
    '/sitemaps/products-0.xml',
    '/sitemaps/products-01.xml',
    `/sitemaps/products-${absent}.xml`,
    '/sitemaps/cas-0.xml',
    '/sitemaps/en-cas-1.xml',
    '/sitemaps/nonexistent-section.xml',
  ]) {
    expect((await request.get(path)).status(), path).toBe(404);
  }
});
