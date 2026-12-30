import type { FacetKey, FacetValue } from '@/types/catalog';
import { TRANSLATED_FACETS } from '@/lib/catalog';

type T = ((key: string) => string) & { has: (key: string) => boolean };

/** Подпись значения фильтра: перечисления — из словаря, остальное — как в данных */
export function facetValueLabel(t: T, key: FacetKey, value: Pick<FacetValue, 'value' | 'label'>): string {
  if (key === 'pack' && value.value === 'custom') return t('values.packCustom');
  const translation = `values.${key}.${value.value}`;
  if (TRANSLATED_FACETS.includes(key) && t.has(translation)) return t(translation);
  return value.label;
}
