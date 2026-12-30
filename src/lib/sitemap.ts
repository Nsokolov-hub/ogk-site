/**
 * Sitemap (ТЗ SEO-04, EN-02): индекс /sitemap.xml и файлы по типам страниц — pages, catalog, products (по 25 000 URL),
 * substances, cas (вещества по CAS, по 25 000 URL), brands, services, solutions, articles. Только канонические URL
 * с ответом 200 и index, с lastmod.
 * Английские файлы (en-*) — только для страниц с переводом (EN-05): главная, каталог, бренды, услуги,
 * страницы доверия, субстанции и карточки с английским текстом.
 */
import type { SeoFields } from '@/types/content';
import type { Schemas } from './api-types';
import { api } from './backend';
import { isLandingIndexable } from './category-page';
import { pageList } from './content';
import { brandsFor, getArticles, getAuthors, getServices, getSolutions } from './content-api';
import { allLandings, landingFor, landingHref } from './landings';
import { getCasIndex, getCasSitemap, getSubstanceList } from './product-api';
import { absoluteUrl, CAS_EN_INDEXED, SITE_URL } from './seo';

/** Карточек в одном файле: столько отдаёт API за страницу (SEO-04) */
export const PRODUCTS_PER_FILE = 25_000;

type ApiCategoryEntry = Schemas['CategoryNode'];
type ProductsPage = Schemas['SitemapPage'];

const productsPage = (page: number) => api<ProductsPage>('/public/catalog/sitemap', { page }, { revalidate: 3600, tags: ['catalog'] });

interface Entry {
  path: string;
  lastmod: string;
  hasEn?: boolean;
}

const max = (dates: string[]) => dates.reduce((a, b) => (a > b ? a : b), '1970-01-01');

/** Все разделы, кроме карточек товаров: карточки идут отдельными файлами products-N */
async function sections(): Promise<Record<string, Entry[]>> {
  const [tree, root, substancesAll, brands, services, solutions, articles, authors, trust, home, landings, casIndex] = await Promise.all([
    api<ApiCategoryEntry[]>('/public/catalog/tree', undefined, { revalidate: 3600, tags: ['catalog'] }),
    api<Schemas['CategoryOut']>('/public/catalog/category', { path: '' }, { revalidate: 3600, tags: ['catalog'] }),
    getSubstanceList(),
    brandsFor('ru'),
    getServices('ru'),
    getSolutions('ru'),
    getArticles('ru'),
    getAuthors(),
    pageList<SeoFields & { slug: string }>('trust', 'ru'),
    pageList<{ updatedAt?: string }>('home', 'ru'),
    allLandings(),
    // Указатель не должен ронять всю карту сайта: без него остаются страницы самих веществ
    getCasIndex().catch(() => ({ letters: [], total: 0, popular: [] })),
  ]);
  const categories = tree.flatMap((c) => [c, ...(c.children ?? [])]);
  const catalogUpdated = max(categories.map((c) => c.updatedAt ?? '').filter(Boolean));
  const substances = substancesAll.filter((s) => s.indexable);
  const indexableAuthors = authors.filter((a) => a.bio?.length);
  const landingFlags = await Promise.all(landings.map(isLandingIndexable));
  const hasEn = new Map(categories.map((c) => [c.path, !!c.hasEn]));
  const homeUpdated = home[0]?.updatedAt || catalogUpdated;

  return {
    pages: [
      { path: '/', lastmod: homeUpdated, hasEn: true },
      ...trust.map((p) => ({ path: `/${p.slug}/`, lastmod: p.updatedAt, hasEn: p.hasEn })),
      { path: '/brands/', lastmod: max(brands.map((b) => b.updatedAt)), hasEn: true },
      { path: '/services/', lastmod: max(services.map((s) => s.updatedAt)), hasEn: true },
      { path: '/solutions/', lastmod: max(solutions.map((s) => s.updatedAt)) },
      { path: '/articles/', lastmod: max(articles.map((a) => a.updatedAt)) },
      { path: '/substances/', lastmod: catalogUpdated, hasEn: true },
      // Указатель веществ по CAS и первые страницы его букв. Страницы ?page=N в карту не идут (аудит 11.11.2026):
      // это служебная пагинация, робот доходит до неё по ссылкам, а сами вещества перечислены в файлах cas-N
      ...(casIndex.total
        ? [
            { path: '/cas/', lastmod: catalogUpdated, hasEn: CAS_EN_INDEXED },
            ...casIndex.letters.map((l) => ({ path: `/cas/letter/${l.letter}/`, lastmod: catalogUpdated, hasEn: CAS_EN_INDEXED })),
          ]
        : []),
      ...indexableAuthors.map((a) => ({ path: `/authors/${a.slug}/`, lastmod: max(articles.filter((x) => x.authorSlug === a.slug).map((x) => x.updatedAt)) })),
    ],
    catalog: [
      { path: '/catalog/', lastmod: catalogUpdated, hasEn: !!root.content.en },
      ...categories.map((c) => ({ path: `/catalog/${c.path}/`, lastmod: c.updatedAt || catalogUpdated, hasEn: !!c.hasEn })),
      // SEO-посадочные из срезов (URL-07) — только с достаточным числом позиций
      ...landings
        .filter((_, i) => landingFlags[i])
        .map((l) => ({ path: landingHref(l), lastmod: landingFor(l, 'ru').updatedAt, hasEn: !!hasEn.get(l.parent) && landingFor(l, 'en').hasEn })),
    ],
    substances: substances.map((s) => ({ path: `/substances/${s.slug}/`, lastmod: catalogUpdated, hasEn: s.hasEn })),
    brands: brands.map((b) => ({ path: `/brands/${b.slug}/`, lastmod: b.updatedAt, hasEn: b.hasEn })),
    services: services.map((s) => ({ path: `/services/${s.slug}/`, lastmod: s.updatedAt, hasEn: s.hasEn })),
    solutions: solutions.map((s) => ({ path: `/solutions/${s.slug}/`, lastmod: s.updatedAt, hasEn: s.hasEn })),
    articles: articles.map((a) => ({ path: `/articles/${a.slug}/`, lastmod: a.updatedAt, hasEn: a.hasEn })),
  };
}

async function productEntries(n: number): Promise<Entry[]> {
  const page = await productsPage(n);
  if (page.page !== n || n > page.pageCount) return [];
  return page.items.map((p) => ({ path: `/product/${p.slug}/`, lastmod: p.updatedAt, hasEn: p.hasEn }));
}

/** Вещества по CAS (/cas/<cas>/): английские версии в карту идут только при CAS_EN_INDEXED (lib/seo) */
async function casEntries(n: number): Promise<Entry[]> {
  const page = await getCasSitemap(n);
  if (n > page.pageCount) return [];
  return page.items.map((c) => ({ path: `/cas/${c.cas}/`, lastmod: c.updatedAt, hasEn: CAS_EN_INDEXED }));
}

/** Файлы карты: ru — как есть, en-* — только переведённые страницы; пустые файлы не выводим */
function files(name: string, entries: Entry[]): Record<string, { loc: string; lastmod: string }[]> {
  const out: Record<string, { loc: string; lastmod: string }[]> = {};
  if (entries.length) out[name] = entries.map((e) => ({ loc: absoluteUrl('ru', e.path), lastmod: e.lastmod }));
  const en = entries.filter((e) => e.hasEn).map((e) => ({ loc: absoluteUrl('en', e.path), lastmod: e.lastmod }));
  if (en.length) out[`en-${name}`] = en;
  return out;
}

export async function sitemapFiles(): Promise<Record<string, { loc: string; lastmod: string }[]>> {
  const all: Record<string, { loc: string; lastmod: string }[]> = {};
  for (const [name, entries] of Object.entries(await sections())) Object.assign(all, files(name, entries));
  const first = await productsPage(1);
  for (let n = 1; n <= first.pageCount && first.total > 0; n += 1) {
    Object.assign(all, files(`products-${n}`, n === 1 ? first.items.map((p) => ({ path: `/product/${p.slug}/`, lastmod: p.updatedAt, hasEn: p.hasEn })) : await productEntries(n)));
  }
  const cas = await getCasSitemap(1);
  for (let n = 1; n <= cas.pageCount && cas.total > 0; n += 1) {
    Object.assign(all, files(`cas-${n}`, await casEntries(n)));
  }
  return all;
}

const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

export async function sitemapIndexXml(): Promise<string> {
  const all = await sitemapFiles();
  const items = Object.entries(all)
    .map(([name, urls]) => `  <sitemap>\n    <loc>${SITE_URL}/sitemaps/${name}.xml</loc>\n    <lastmod>${max(urls.map((u) => u.lastmod))}</lastmod>\n  </sitemap>`)
    .join('\n');
  return `<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${items}\n</sitemapindex>\n`;
}

export async function sitemapFileXml(name: string): Promise<string | null> {
  const numbered = name.match(/^(?:en-)?(products|cas)-(\d+)$/);
  let urls: { loc: string; lastmod: string }[] | undefined;
  if (numbered) {
    const [, section, rawPage] = numbered;
    const page = Number(rawPage);
    if (!Number.isSafeInteger(page) || page < 1 || String(page) !== rawPage) return null;
    if (section === 'cas' && name.startsWith('en-') && !CAS_EN_INDEXED) return null;
    const entries = section === 'products' ? await productEntries(page) : await casEntries(page);
    urls = files(`${section}-${page}`, entries)[name];
  } else {
    const section = name.replace(/^en-/, '');
    if (!['pages', 'catalog', 'substances', 'brands', 'services', 'solutions', 'articles'].includes(section)) return null;
    const entries = await sections();
    urls = files(section, entries[section])[name];
  }
  if (!urls) return null;
  const items = urls.map((u) => `  <url>\n    <loc>${esc(u.loc)}</loc>\n    <lastmod>${u.lastmod}</lastmod>\n  </url>`).join('\n');
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${items}\n</urlset>\n`;
}
