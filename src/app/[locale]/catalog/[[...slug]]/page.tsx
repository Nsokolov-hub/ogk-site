import type { Metadata } from 'next';
import { notFound } from 'next/navigation';
import { ArrowUpRight } from 'lucide-react';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import { ActiveFilters } from '@/components/catalog/ActiveFilters';
import { CatalogFilters } from '@/components/catalog/CatalogFilters';
import { CategorySections } from '@/components/catalog/CategorySections';
import { MobileFilters } from '@/components/catalog/MobileFilters';
import { ProductListing } from '@/components/catalog/ProductListing';
import { SortControl } from '@/components/catalog/SortControl';
import { Breadcrumbs } from '@/components/layout/Breadcrumbs';
import { SearchBox } from '@/components/search/SearchBox';
import { breadcrumbsLd, faqLd, JsonLd } from '@/components/seo/JsonLd';
import { Container } from '@/components/ui/Container';
import { Link } from '@/i18n/navigation';
import { getCatalogTree, getSiteSettings } from '@/lib/api';
import { catalogHref, countSelected, parseCatalogQuery, type SearchParams } from '@/lib/catalog';
import { getCatalogListing } from '@/lib/catalog-api';
import { getCategoryPage, isLandingIndexable } from '@/lib/category-page';
import { cn } from '@/lib/cn';
import { previewParam } from '@/lib/content';
import { pageMetadata } from '@/lib/seo';

type Props = {
  params: Promise<{ locale: Locale; slug?: string[] }>;
  searchParams: Promise<SearchParams>;
};

async function load(locale: Locale, slug: string[], sp: SearchParams) {
  const t = await getTranslations({ locale, namespace: 'catalog' });
  // preview — черновик раздела или посадочной из админки по подписанной ссылке
  return getCategoryPage(slug, locale, { home: t('home'), catalog: t('catalog'), categories: t('categories') }, previewParam(sp.preview));
}

/**
 * SEO (ТЗ URL-06, URL-08): фильтры и сортировка — noindex, follow и canonical на категорию;
 * пагинация — canonical на себя и «— страница N» в Title.
 * Посадочная из среза (URL-07) — своя каноническая страница; индексируется, если в срезе достаточно позиций.
 */
export async function generateMetadata({ params, searchParams }: Props): Promise<Metadata> {
  const { locale, slug = [] } = await params;
  const data = await load(locale, slug, await searchParams);
  if (!data) return {};
  const t = await getTranslations({ locale, namespace: 'catalog' });
  const q = parseCatalogQuery(await searchParams);
  const filtered = countSelected(q.filters) > 0 || q.sort !== 'popular';
  const paged = !filtered && q.page > 1;
  const title = paged ? `${data.content.title} ${t('pageTitle', { n: q.page })}` : data.content.title;

  return pageMetadata({
    locale,
    path: data.href,
    title,
    description: data.content.description,
    // Фильтры и сортировка — noindex, follow, canonical на категорию; пагинация — canonical на себя
    index: !filtered && (!data.landing || (await isLandingIndexable(data.landing))),
    hasEn: data.hasEn,
    canonicalQuery: paged ? `page=${q.page}` : undefined,
  });
}

export default async function CatalogPage({ params, searchParams }: Props) {
  const { locale, slug = [] } = await params;
  setRequestLocale(locale);
  const data = await load(locale, slug, await searchParams);
  if (!data) notFound();
  const t = await getTranslations({ locale, namespace: 'catalog' });

  const query = parseCatalogQuery(await searchParams);
  const [listing, settings, tree] = await Promise.all([
    getCatalogListing({
      path: data.landing ? data.landing.parent.split('/') : slug,
      preset: data.preset,
      filters: query.filters,
      sort: query.sort,
      page: query.page,
      facetKeys: data.content.facets,
      locale,
    }),
    getSiteSettings(locale),
    !data.category ? getCatalogTree(locale) : Promise.resolve([]),
  ]);
  if (query.page > listing.pageCount && listing.total > 0) notFound();

  // Ключ выборки: при смене фильтров, сортировки или страницы клиентские блоки начинают с чистого состояния
  const queryKey = catalogHref('', query) || 'all';
  const ld: Record<string, unknown>[] = [breadcrumbsLd(data.breadcrumbs, settings.siteUrl, locale, data.href)];
  // Тексты раздела и вопросы — только на первой странице (аудит 12.11.2026): страницы 2, 3… повторяли их целиком
  const firstPage = query.page <= 1;
  if (firstPage && data.content.faq?.length) ld.push(faqLd(data.content.faq));

  return (
    <>
      <JsonLd data={ld} />
      <Container className="pt-24 lg:pt-28">
        <Breadcrumbs items={data.breadcrumbs} />
        <h1 className="mt-4 max-w-[36ch] text-title font-semibold text-text">{data.content.h1}</h1>
        <p className="mt-3 max-w-[76ch] text-lead text-text-secondary">{data.content.intro}</p>

        {/* На корне — реальные разделы и краткий перечень подразделов из дерева каталога. */}
        {!data.category && tree.length ? (
          <nav aria-label={t('categories')} className="mt-7 hidden md:block">
            <ul className="grid gap-3 md:grid-cols-2 lg:grid-cols-4">
              {tree.map((item) => (
                <li key={item.href}>
                  <Link href={item.href} className="group flex h-full min-h-24 flex-col gap-2 rounded-card border border-border bg-surface p-4 transition-colors hover:border-accent/65">
                    <div className="flex items-start justify-between gap-3">
                      <h2 className="chem-wrap text-body font-semibold text-text group-hover:text-accent">{item.name}</h2>
                      <ArrowUpRight aria-hidden size={18} strokeWidth={1.5} className="shrink-0 text-accent" />
                    </div>
                    {item.children?.length ? <p className="text-small text-text-secondary">{item.children.slice(0, 3).map((child) => child.name).join(' · ')}</p> : null}
                  </Link>
                </li>
              ))}
            </ul>
          </nav>
        ) : null}

        <nav aria-label={t('categories')} className={cn('mt-5 min-w-0', !data.category && tree.length && 'md:hidden')}>
          <ul className="flex max-w-full items-center gap-2 overflow-x-auto px-px py-1 [scrollbar-width:thin] md:flex-wrap md:overflow-visible">
            {data.nav.parent ? (
              <li className="shrink-0">
                <Link href={data.nav.parent.href} className="inline-flex min-h-11 items-center rounded-pill border border-border px-4 text-small text-text-secondary transition-colors hover:border-accent hover:text-accent">{data.nav.parent.label}</Link>
              </li>
            ) : null}
            {data.nav.items.map((item) => (
              <li key={item.href} className="shrink-0">
                <Link href={item.href} aria-current={item.active ? 'page' : undefined} className={cn('inline-flex min-h-11 items-center whitespace-nowrap rounded-pill border px-4 text-small transition-colors', item.active ? 'border-accent bg-accent/10 font-medium text-accent' : 'border-border text-text-secondary hover:border-accent hover:text-accent')}>
                  {item.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>

        {/* Подборки — SEO-посадочные раздела, ссылки сохраняются. */}
        {data.landings.length ? (
          <nav aria-label={t('landings')} className="mt-5 flex flex-wrap items-center gap-2">
            <span className="mr-1 text-small text-text-secondary">{t('landings')}:</span>
            {data.landings.map((l) => (
              <Link key={l.href} href={l.href} aria-current={l.active ? 'page' : undefined} className={cn('inline-flex min-h-10 items-center rounded-pill border px-4 text-small transition-colors', l.active ? 'border-accent bg-accent/10 text-accent' : 'border-border bg-surface text-text hover:text-accent')}>
                {l.label}
              </Link>
            ))}
          </nav>
        ) : null}

        <div className={cn('mt-6 grid items-start gap-4 md:mt-8', listing.facets.length && 'lg:grid-cols-[228px_minmax(0,1fr)] xl:grid-cols-[248px_minmax(0,1fr)]')}>
          {listing.facets.length ? (
            <aside className="hidden lg:block">
              <div className="sticky top-24 max-h-[calc(100svh-7rem)] overflow-y-auto overscroll-contain rounded-card border border-border bg-surface px-4 [scrollbar-width:thin]">
                <CatalogFilters key={`filters-${queryKey}`} facets={listing.facets} basePath={data.href} query={query} />
              </div>
            </aside>
          ) : null}

          <div className="min-w-0">
            <ProductListing
              key={`list-${queryKey}`}
              initial={listing}
              path={data.landing ? data.landing.parent.split('/') : slug}
              preset={data.preset}
              basePath={data.href}
              query={query}
              wide={!listing.facets.length}
              controls={(
                <div className="flex flex-wrap items-center gap-3">
                  <SearchBox size="md" place="catalog" requestHref="#catalog-request" className="basis-full xl:min-w-[220px] xl:flex-1 xl:basis-auto" />
                  <div className="flex min-w-0 flex-wrap items-center justify-between gap-3">
                    {listing.facets.length ? (
                      <MobileFilters key={`mobile-${queryKey}`} facets={listing.facets} basePath={data.href} query={query} nav={data.nav} className="lg:hidden" />
                    ) : null}
                    <SortControl key={`sort-${queryKey}`} basePath={data.href} query={query} />
                  </div>
                  {countSelected(query.filters) ? <div className="w-full"><ActiveFilters facets={listing.facets} basePath={data.href} query={query} /></div> : null}
                </div>
              )}
            />
          </div>
        </div>

        <CategorySections data={data} docs={settings.docs} withText={firstPage} />
      </Container>
    </>
  );
}
