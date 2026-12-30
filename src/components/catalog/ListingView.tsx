'use client';

import { useEffect, useState, type ReactNode } from 'react';
import { LayoutGrid, List } from 'lucide-react';
import { useTranslations } from 'next-intl';
import type { ProductPreview } from '@/types/catalog';
import { ProductCard } from '@/components/product/ProductCard';
import { cn } from '@/lib/cn';
import { ProductTable } from './ProductTable';

const VIEW_KEY = 'ogk-catalog-view';
export type ListingView = 'grid' | 'table';

export function useListingView() {
  const [view, setView] = useState<ListingView>('grid');
  useEffect(() => {
    try {
      if (window.localStorage.getItem(VIEW_KEY) === 'table') setView('table');
    } catch {
      // Storage is optional.
    }
  }, []);
  const changeView = (value: ListingView) => {
    setView(value);
    try {
      window.localStorage.setItem(VIEW_KEY, value);
    } catch {
      // Storage is optional.
    }
  };
  return { view, changeView };
}

export function ListingViewSwitch({ view, onChange }: { view: ListingView; onChange: (value: ListingView) => void }) {
  const t = useTranslations('catalog');
  return (
    <div role="group" aria-label={t('view')} className="inline-flex shrink-0 items-center gap-1">
      {([
        { value: 'grid', label: t('viewGrid'), icon: LayoutGrid },
        { value: 'table', label: t('viewTable'), icon: List },
      ] as const).map(({ value, label, icon: Icon }) => (
        <button key={value} type="button" title={label} aria-label={label} aria-pressed={view === value} onClick={() => onChange(value)} className={cn('inline-grid size-11 place-items-center rounded-pill border transition-colors', view === value ? 'border-accent bg-accent/10 text-accent' : 'border-border text-text-secondary hover:border-text-secondary hover:text-text')}>
          <Icon aria-hidden size={18} strokeWidth={1.6} />
        </button>
      ))}
    </div>
  );
}

/** Search results use the same persistent card/table preference as catalogue categories. */
export function SearchProductListing({ items, total, controls, empty }: { items: ProductPreview[]; total: number; controls?: ReactNode; empty: string }) {
  const t = useTranslations('catalog');
  const { view, changeView } = useListingView();
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-card border border-border bg-surface p-3">
        {controls}
        <div className="flex flex-1 items-center justify-between gap-3 sm:flex-none">
          <p className="text-small font-medium text-text-secondary">{t('found', { count: total })}</p>
          <ListingViewSwitch view={view} onChange={changeView} />
        </div>
      </div>
      {!items.length ? <p className="rounded-card border border-border bg-surface p-5 text-body text-text-secondary">{empty}</p> : view === 'grid' ? (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((product) => <li key={product.id}><ProductCard product={product} size="md" place="search" /></li>)}
        </ul>
      ) : <ProductTable items={items} caption={t('tableCaption')} place="search" />}
    </>
  );
}
