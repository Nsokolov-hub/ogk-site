'use client';

import { useEffect, useState, type ReactNode } from 'react';
import { SearchX } from 'lucide-react';
import { useLocale, useTranslations } from 'next-intl';
import type { Locale } from '@/i18n/routing';
import type { CatalogFilters, CatalogListing } from '@/types/catalog';
import { ProductCard, ProductCardSkeleton } from '@/components/product/ProductCard';
import { Button } from '@/components/ui/Button';
import { catalogHref, countSelected, type CatalogQuery } from '@/lib/catalog';
import { getCatalogListing } from '@/lib/catalog-api';
import { useCatalogNav } from '@/lib/catalog-nav';
import { cn } from '@/lib/cn';
import { Pagination } from './Pagination';
import { ProductTable } from './ProductTable';
import { ListingViewSwitch, useListingView } from './ListingView';

/**
 * Выдача категории: первая страница приходит с сервера (SSR), «Показать ещё» догружает следующую.
 * Вид «Карточки / Таблица» запоминается в браузере.
 */
export function ProductListing({
  initial,
  path,
  preset,
  basePath,
  query,
  controls,
  wide,
}: {
  initial: CatalogListing;
  path: string[];
  /** Фиксированные фильтры SEO-посадочной */
  preset?: CatalogFilters;
  basePath: string;
  query: CatalogQuery;
  controls?: ReactNode;
  wide?: boolean;
}) {
  const t = useTranslations('catalog');
  const locale = useLocale() as Locale;
  const pending = useCatalogNav((s) => s.pending);
  const [items, setItems] = useState(initial.items);
  const [lastPage, setLastPage] = useState(initial.page);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const { view, changeView } = useListingView();

  useEffect(() => {
    // После смены фильтров или страницы возвращаем начало выдачи в поле зрения
    const el = document.getElementById('catalog-results');
    if (el && el.getBoundingClientRect().top < 0) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, []);

  const loadMore = async () => {
    if (loading) return;
    setLoading(true);
    setError(false);
    try {
      const res = await getCatalogListing({ path, preset, filters: query.filters, sort: query.sort, page: lastPage + 1, facetKeys: [], locale });
      setItems((prev) => [...prev, ...res.items]);
      setLastPage(res.page);
    } catch {
      setError(true);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div id="catalog-results" className="scroll-mt-28">
      <div className="rounded-card border border-border bg-surface p-3">
        {controls}
        <div className={cn('flex flex-wrap items-center justify-between gap-3', controls && 'mt-3 border-t border-border pt-3')}>
          <p className="text-small text-text-secondary" aria-live="polite">
            {t('found', { count: initial.total })}
          </p>
          <ListingViewSwitch view={view} onChange={changeView} />
        </div>
      </div>

      <div aria-busy={pending || loading} className={cn('mt-4 transition-opacity duration-200', pending && 'pointer-events-none opacity-50')}>
        {items.length === 0 ? (
          <div className="flex flex-col items-start gap-4 rounded-card border border-border bg-surface p-6 md:p-8">
            <SearchX aria-hidden size={32} strokeWidth={1.5} className="text-accent" />
            <h2 className="text-h4 font-medium text-text">{t('empty.title')}</h2>
            <p className="max-w-[560px] text-body text-text-secondary">{t('empty.text')}</p>
            <div className="flex flex-wrap gap-3">
              {countSelected(query.filters) ? (
                <Button href={catalogHref(basePath, { sort: query.sort })} variant="menu" size="m">
                  {t('empty.reset')}
                </Button>
              ) : null}
              <Button href="#catalog-request" size="m">
                {t('empty.request')}
              </Button>
            </div>
          </div>
        ) : view === 'grid' ? (
          <ul className={cn('grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3', wide ? 'lg:grid-cols-3' : 'lg:grid-cols-2 xl:grid-cols-3')}>
            {items.map((p, i) => (
              <li key={p.id}>
                <ProductCard product={p} size="md" place="list" priority={i < 3 && lastPage === initial.page} />
              </li>
            ))}
            {loading
              ? Array.from({ length: 3 }, (_, i) => (
                  <li key={`sk-${i}`}>
                    <ProductCardSkeleton />
                  </li>
                ))
              : null}
          </ul>
        ) : (
          <ProductTable items={items} caption={t('tableCaption')} />
        )}
      </div>

      {error ? (
        <p role="alert" className="mt-6 text-center text-small text-error">
          {t('loadError')}
        </p>
      ) : null}

      {lastPage < initial.pageCount ? (
        <div className="mt-8 flex justify-center">
          <Button variant="menu" size="m" aria-disabled={loading || undefined} onClick={() => void loadMore()}>
            {loading ? t('loading') : t('showMorePage')}
          </Button>
        </div>
      ) : null}

      <Pagination basePath={basePath} query={query} start={initial.page} end={lastPage} pageCount={initial.pageCount} />
    </div>
  );
}
