'use client';

import { useState } from 'react';
import Image from 'next/image';
import { useTranslations } from 'next-intl';
import type { ProductPreview } from '@/types/catalog';
import { cn } from '@/lib/cn';
import { packKind } from '@/lib/pack-kind';
import { VialPlaceholder } from './VialPlaceholder';

/**
 * Изображение товара: фото производителя → 2D-структура → рисунок тары по разделу и фасовке (lib/pack-kind).
 * Окно превью по эталону: тёмный фон, скругление 16 px, флакон 88 % по центру с отступом сверху 14 px.
 * У флакона свечение нарисовано в самом SVG; фото и структуре даём такое же свечение фоном окна.
 */
export function ProductImage({
  product,
  sizes,
  catalogTile = false,
  priority,
  note,
  className,
}: {
  product: ProductPreview;
  sizes: string;
  catalogTile?: boolean;
  priority?: boolean;
  /** Подпись под рисунком тары «упаковка может отличаться» — на странице товара */
  note?: boolean;
  className?: string;
}) {
  const t = useTranslations('product');
  const [failed, setFailed] = useState(false);
  const kind = packKind(product);
  // В рядах каталога тара показана в едином масштабе и с общей этикеткой.
  const img = catalogTile && kind !== 'box' ? undefined : product.image;

  return (
    <div className={cn('relative isolate aspect-square overflow-hidden rounded-field bg-well', className)}>
      {img && !failed ? (
        <>
          <span
            aria-hidden
            className="absolute inset-0 -z-10 bg-[radial-gradient(circle_at_50%_52%,var(--color-glow),transparent_40%)]" // taste-skill-ignore: то же свечение, что у флакона в эталоне
          />
          <Image
            src={img.src}
            alt={img.alt}
            fill
            sizes={sizes}
            priority={priority}
            unoptimized={img.src.endsWith('.svg')}
            onError={() => setFailed(true)}
            className={cn('object-contain', catalogTile ? 'p-1' : img.kind === 'structure' ? 'p-[12%]' : 'p-3')}
          />
        </>
      ) : (
        <div className={cn('absolute inset-0 flex items-center justify-center', !catalogTile && 'pt-[14px]')}>
          <VialPlaceholder
            name={product.name}
            cas={product.cas}
            brand={product.brand.name}
            code={product.catalogNumber}
            kind={kind}
            className="h-[88%] w-[88%]"
          />
          {note ? (
            <span className="absolute inset-x-4 bottom-3 text-center text-caption text-text-secondary">{t('packIllustration')}</span>
          ) : null}
        </div>
      )}
    </div>
  );
}
