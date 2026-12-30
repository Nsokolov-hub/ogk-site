'use client';

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import type { ProductPreview } from '@/types/catalog';
import { Link } from '@/i18n/navigation';
import { track } from '@/lib/analytics';
import { AddToRfqButton } from './AddToRfqButton';
import { AvailabilityBadge } from './AvailabilityBadge';
import { OneClickButton } from './OneClickButton';
import { PackagingSelect } from './PackagingSelect';
import { ProductImage } from './ProductImage';

/** A compact specification-first product card. The catalogue illustration is retained as a thumbnail. */
export function ProductCard({
  product,
  place = 'list',
  priority,
}: {
  product: ProductPreview;
  size?: 'sm' | 'md';
  place?: 'list' | 'search' | 'card';
  priority?: boolean;
}) {
  const t = useTranslations('product');
  const [packagingId, setPackagingId] = useState<string | null>(product.packagings[0]?.id ?? null);
  const titleId = `pc-${product.id}`;
  const numberLabel = product.cardType === 'equipment' ? t('partNumber') : t('catalogNumber');
  const labelClass = 'shrink-0 text-text-secondary';
  const valueClass = 'min-w-0 break-words text-right font-mono tabular-nums text-text';

  return (
    <article aria-labelledby={titleId} className="group flex h-full min-w-0 flex-col gap-3 rounded-card border border-card-line bg-card p-4">
      <div className="flex min-w-0 items-center justify-between gap-2">
        {!product.brand.page ? (
          <span className="chem-wrap min-w-0 text-caption font-medium text-accent">{product.brand.name}</span>
        ) : (
          <Link href={`/brands/${product.brand.slug}/`} className="chem-wrap min-w-0 text-caption font-medium text-accent transition-colors hover:text-accent-hover">
            {product.brand.name}
          </Link>
        )}
        <AvailabilityBadge availability={product.availability} place="label" />
      </div>

      <div className="grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)_64px] items-start gap-3">
        <h3 id={titleId} className="chem-wrap min-w-0 text-body font-semibold leading-snug text-text">
          <Link
            href={`/product/${product.slug}/`}
            onClick={() => {
              if (place === 'search') track('search_result_click', { sku: product.catalogNumber, brand: product.brand.name, destination: `/product/${product.slug}/`, mode: 'page' });
            }}
            title={product.name}
            className="line-clamp-3 transition-colors hover:text-accent"
          >
            {product.name}
          </Link>
        </h3>
        <ProductImage product={product} catalogTile sizes="64px" priority={priority} className="w-16" />
      </div>

      <dl className="grid gap-1.5 text-caption">
        <div className="flex justify-between gap-2">
          <dt className={labelClass}>{numberLabel}</dt>
          <dd className={valueClass}>{product.catalogNumber}</dd>
        </div>
        {product.cas ? (
          <div className="flex justify-between gap-2">
            <dt className={labelClass}>CAS</dt>
            <dd className={valueClass}>{product.cas}</dd>
          </div>
        ) : null}
        {product.packagings.length === 1 ? (
          <div className="flex justify-between gap-2">
            <dt className={labelClass}>{t('packaging')}</dt>
            <dd className={valueClass}>{product.packagings[0].label}</dd>
          </div>
        ) : null}
      </dl>

      {product.packagings.length > 1 ? (
        <PackagingSelect product={product} value={packagingId ?? ''} onChange={setPackagingId} compact />
      ) : null}
      {product.customPackaging ? <p className="text-caption text-accent">{t('anyPackaging')}</p> : null}
      <div className="mt-auto grid gap-2 pt-1">
        <AddToRfqButton product={product} packagingId={packagingId} place={place} variant="primary" inCartVariant="menu" className="h-11 min-w-0 px-3 text-small sm:px-3 sm:text-small" />
        <OneClickButton product={product} packagingId={packagingId} variant="secondary" className="h-11 min-w-0 border-border bg-transparent px-3 text-small text-text sm:px-3 sm:text-small" />
      </div>
    </article>
  );
}

/** Скелет карточки на время загрузки */
export function ProductCardSkeleton() {
  return (
    <div aria-hidden className="flex h-full animate-pulse flex-col gap-3 rounded-card border border-card-line bg-card p-4">
      <div className="flex justify-between"><div className="h-4 w-16 rounded-pill bg-surface-strong" /><div className="h-5 w-20 rounded-pill bg-surface-strong" /></div>
      <div className="grid grid-cols-[minmax(0,1fr)_64px] gap-3"><div className="space-y-2"><div className="h-4 w-full rounded-pill bg-surface-strong" /><div className="h-4 w-2/3 rounded-pill bg-surface-strong" /></div><div className="size-16 rounded-field bg-well" /></div>
      <div className="h-3 w-full rounded-pill bg-surface-strong" />
      <div className="h-3 w-5/6 rounded-pill bg-surface-strong" />
      <div className="mt-auto h-11 rounded-pill bg-surface-strong" />
      <div className="h-11 rounded-pill bg-surface-strong" />
    </div>
  );
}
