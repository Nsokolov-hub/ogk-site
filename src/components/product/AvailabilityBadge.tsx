import { useTranslations } from 'next-intl';
import type { Availability } from '@/types/catalog';
import { cn } from '@/lib/cn';

/** Availability is reported by the catalogue (including verified supplier stock). */
export function AvailabilityBadge({
  availability,
  place = 'card',
  className,
}: {
  availability?: Availability;
  place?: 'card' | 'inline' | 'page' | 'label';
  className?: string;
}) {
  const t = useTranslations('product');
  const inStock = availability === 'in_stock';
  return (
    <span
      className={cn(
        'pointer-events-none z-[1] shrink-0 items-center gap-1.5 rounded-pill px-2.5 py-1 text-caption font-medium leading-none',
        place === 'card' && 'absolute right-3 top-3 hidden sm:inline-flex',
        place === 'inline' && 'mb-1.5 inline-flex w-fit sm:hidden',
        place === 'page' && 'absolute right-4 top-4 inline-flex',
        place === 'label' && 'inline-flex w-fit',
        inStock ? 'bg-accent/12 text-accent' : 'bg-surface-strong text-text-secondary',
        className,
      )}
    >
      {inStock ? <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-accent" /> : null}
      {inStock ? t('inStock') : t('onOrder')}
    </span>
  );
}
