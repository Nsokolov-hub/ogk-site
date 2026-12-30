'use client';

import { useId, useMemo, useState } from 'react';
import { Check, ShoppingCart } from 'lucide-react';
import { useLocale, useTranslations } from 'next-intl';
import type { ProductPreview } from '@/types/catalog';
import { Button } from '@/components/ui/Button';
import { Link } from '@/i18n/navigation';
import { track } from '@/lib/analytics';
import { cn } from '@/lib/cn';
import { openCartDrawer } from '@/lib/cart-drawer';
import { rfqKey, useRfqStore } from '@/lib/rfq-store';
import { itemFromProduct } from '@/lib/rfq-item';
import { defaultProductSelection } from '@/lib/product-selection';

/**
 * Позиции субстанции с выбором нескольких строк и добавлением в корзину одним действием (ТЗ SC-05).
 * Группы: стандарты API, примеси, метаболиты, меченые соединения; у страницы CAS — разделы каталога.
 * Без JS — обычные ссылки на карточки.
 */
export function SubstancePicker({
  groups,
  headingLevel = 'h2',
}: {
  /** role — ключ группы: роль у субстанции (api, impurity…) или раздел каталога у страницы CAS */
  groups: { role: string; title: string; items: ProductPreview[] }[];
  headingLevel?: 'h2' | 'h3';
}) {
  const locale = useLocale();
  const t = useTranslations('substancePage.picker');
  const tp = useTranslations('product');
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [added, setAdded] = useState<number | null>(null);
  const add = useRfqStore((s) => s.add);
  const cartItems = useRfqStore((s) => s.items);
  const cartKeys = useMemo(() => new Set(cartItems.map((i) => i.key)), [cartItems]);
  const all = groups.flatMap((g) => g.items);
  const Heading = headingLevel;

  const toggle = (id: string) => {
    setAdded(null);
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleGroup = (items: ProductPreview[], on: boolean) => {
    setAdded(null);
    setSelected((prev) => {
      const next = new Set(prev);
      for (const p of items) {
        if (on) next.add(p.id);
        else next.delete(p.id);
      }
      return next;
    });
  };

  const addSelected = () => {
    const chosen = all.filter((p) => selected.has(p.id));
    for (const p of chosen) {
      add(itemFromProduct(p, defaultProductSelection(p), locale));
      track('add_to_rfq', { sku: p.catalogNumber, brand: p.brand.name, place: 'list' });
    }
    setAdded(chosen.length);
    setSelected(new Set());
  };

  return (
    <div className="flex flex-col gap-10">
      {groups.map((g) => {
        const allOn = g.items.every((p) => selected.has(p.id));
        const groupId = `${uid}-${g.role}`;
        return (
          <section key={g.role} aria-labelledby={groupId}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <Heading id={groupId} className="text-h3 font-medium text-text">
                {g.title} <span className="text-text-secondary">{g.items.length}</span>
              </Heading>
              <button
                type="button"
                onClick={() => toggleGroup(g.items, !allOn)}
                className="inline-flex h-10 items-center rounded-pill px-4 text-small font-medium text-accent transition-colors hover:bg-surface-strong"
              >
                {allOn ? t('unselectGroup') : t('selectGroup')}
              </button>
            </div>
            <ul className="mt-5 flex flex-col gap-2">
              {g.items.map((p) => {
                const checked = selected.has(p.id);
                const inCart = cartKeys.has(rfqKey(p.id, p.packagings[0]?.id ?? null));
                const cb = `${uid}-cb-${p.id}`;
                return (
                  <li
                    key={p.id}
                    className={cn(
                      'grid grid-cols-[auto_minmax(0,1fr)] items-start gap-x-4 gap-y-2 rounded-field border px-4 py-3 transition-colors md:grid-cols-[auto_minmax(0,1fr)_10rem_9rem_minmax(0,11rem)] md:items-center md:px-5',
                      checked ? 'border-accent/60 bg-accent/10' : 'border-border bg-surface',
                    )}
                  >
                    <span className="relative mt-0.5 inline-grid size-5 place-items-center md:mt-0">
                      <input
                        id={cb}
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggle(p.id)}
                        aria-label={t('select', { name: p.name })}
                        className="peer size-5 cursor-pointer appearance-none rounded-[6px] border border-text-secondary transition-colors checked:border-accent checked:bg-accent hover:border-text"
                      />
                      <Check aria-hidden size={14} strokeWidth={3} className="pointer-events-none absolute text-base opacity-0 peer-checked:opacity-100" />
                    </span>
                    <div className="min-w-0">
                      <Link href={`/product/${p.slug}/`} className="chem-wrap line-clamp-2 text-body font-medium text-text transition-colors hover:text-accent" title={p.name}>
                        {p.name}
                      </Link>
                      {inCart ? <p className="mt-1 text-small text-accent">{tp('inRfq')}</p> : null}
                    </div>
                    <p className="col-start-2 text-small text-text md:col-start-auto">
                      <span className="text-text-secondary md:sr-only">{t('brand')} </span>
                      {p.brand.name}
                    </p>
                    <p className="col-start-2 chem-wrap min-w-0 text-small font-mono tabular-nums text-text md:col-start-auto">
                      <span className="text-text-secondary">{tp('catalogNumber')} </span>
                      {p.catalogNumber}
                    </p>
                    <p className="col-start-2 text-small text-text md:col-start-auto">
                      {p.packagings.map((x) => x.label).join(' / ')}
                      {p.customPackaging ? <span className="block text-caption text-accent">{tp('anyPackaging')}</span> : null}
                    </p>
                  </li>
                );
              })}
            </ul>
          </section>
        );
      })}

      {/* Панель действия: появляется, когда что-то выбрано */}
      <div aria-live="polite" className="sticky bottom-[calc(76px+env(safe-area-inset-bottom))] z-20 empty:hidden lg:bottom-4">
        {selected.size > 0 ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-field border border-border bg-surface p-3 shadow-lg" /* taste-skill-ignore: панель плавает над списком */>
            <p className="text-body text-text">{t('selected', { count: selected.size })}</p>
            <Button size="m" onClick={addSelected} iconStart={<ShoppingCart aria-hidden size={18} strokeWidth={1.5} />}>
              {t('addSelected')}
            </Button>
          </div>
        ) : added ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-field border border-border bg-surface p-3 shadow-lg" /* taste-skill-ignore: панель плавает над списком */>
            <p className="text-body text-text">{t('added', { count: added })}</p>
            <Button href="/rfq/" onClick={openCartDrawer} aria-haspopup="dialog" variant="menu" size="m">
              {t('toCart')}
            </Button>
          </div>
        ) : null}
      </div>
    </div>
  );
}
