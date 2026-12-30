'use client';

import { useId, useState } from 'react';
import { CircleAlert, CircleCheck, CircleHelp, Upload } from 'lucide-react';
import { useLocale, useTranslations } from 'next-intl';
import { FormStatus } from '@/components/forms/FormStatus';
import { Button } from '@/components/ui/Button';
import { Select } from '@/components/ui/Select';
import { Textarea } from '@/components/ui/Textarea';
import { track } from '@/lib/analytics';
import { api, apiUrl } from '@/lib/backend';
import { cn } from '@/lib/cn';
import { itemFromProduct } from '@/lib/rfq-item';
import { defaultProductSelection } from '@/lib/product-selection';
import { useRfqStore } from '@/lib/rfq-store';
import type { BatchLineResult } from '@/lib/search';

const SKIP = '__skip__';
const FREE = '__free__';
const CHOOSE = '__choose__';
const MAX_LINES = 200;

/**
 * Запрос по списку (SC-02, SRCH-09): до 200 строк из буфера или файла xlsx/csv. Каждая строка получает статус:
 * найдено точно / несколько кандидатов (выбор) / не найдено (свободная строка). «Добавить всё в корзину».
 * Файл разбирает API сайта, а исходный файл прикладывается к заявке и уходит в CRM.
 */
export function BulkAdd({ onAttach }: { onAttach: (file: File) => void }) {
  const t = useTranslations('rfq.bulk');
  const locale = useLocale();
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const [text, setText] = useState('');
  const [results, setResults] = useState<BatchLineResult[] | null>(null);
  const [choice, setChoice] = useState<Record<number, string>>({});
  const [packChoice, setPackChoice] = useState<Record<number, string>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [added, setAdded] = useState<number | null>(null);
  const add = useRfqStore((s) => s.add);
  const addFree = useRfqStore((s) => s.addFree);

  const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);

  const show = (found: BatchLineResult[]) => {
    setResults(found);
    // An uncertain result requires the buyer's choice, even when search suggested only one product.
    setChoice(Object.fromEntries(found.map((r, i) => [i, r.status === 'none' ? FREE : r.status === 'exact' ? r.candidates[0].id : CHOOSE])));
    setPackChoice(Object.fromEntries(found.map((r, i) => {
      const p = r.candidates[0];
      return [i, p?.matchedPackagingId ?? (p?.packagings.length === 1 ? p.packagings[0].id : CHOOSE)];
    })));
    track('bulk_upload', { rows: found.length, found: found.filter((r) => r.status === 'exact').length });
  };

  const match = async (source: string[]) => {
    setLoading(true);
    setError(false);
    setAdded(null);
    try {
      const data = await api<{ lines: BatchLineResult[] }>('/public/search/batch', undefined, {
        method: 'POST',
        body: { lines: source.slice(0, MAX_LINES), lang: locale },
        revalidate: false,
      });
      show(data.lines);
    } catch {
      setError(true);
    } finally {
      setLoading(false);
    }
  };

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    const name = file.name.toLowerCase();
    if (!/\.(xlsx|csv|txt)$/.test(name)) {
      setNote(t('fileType'));
      return;
    }
    if (!name.endsWith('.txt')) onAttach(file);
    setLoading(true);
    setError(false);
    setAdded(null);
    try {
      const form = new FormData();
      form.append('file', file);
      const res = await fetch(apiUrl('/public/search/batch/file', { lang: locale }), { method: 'POST', body: form });
      if (!res.ok) throw new Error(String(res.status));
      const data = (await res.json()) as { lines: BatchLineResult[] };
      setText(data.lines.map((r) => r.line).join('\n'));
      setNote(t(name.endsWith('.txt') ? 'textFileParsed' : 'fileParsed', { name: file.name, count: data.lines.length }));
      show(data.lines);
    } catch {
      setError(true);
    } finally {
      setLoading(false);
    }
  };

  const addAll = () => {
    if (!results) return;
    if (unresolved > 0) return;
    let n = 0;
    results.forEach((r, i) => {
      const c = choice[i];
      if (c === SKIP) return;
      if (c === FREE) {
        addFree({ name: r.query, quantity: r.quantity });
        n += 1;
        return;
      }
      const p = r.candidates.find((x) => x.id === c);
      if (!p) return;
      const pk = p.packagings.find((pack) => pack.id === packChoice[i]) ?? p.packagings.find((pack) => pack.id === p.matchedPackagingId) ?? p.packagings[0];
      add({ ...itemFromProduct(p, { ...defaultProductSelection(p, pk?.id), quantity: r.quantity }, locale),
        catalogNumber: pk?.catalogNumber ?? (p.matchedPackagingId === pk?.id ? p.matchedCatalogNumber : null) ?? p.catalogNumber });
      track('add_to_rfq', { sku: p.catalogNumber, brand: p.brand.name, place: 'list' });
      n += 1;
    });
    setAdded(n);
    setResults(null);
    setText('');
  };

  const stats = results
    ? { exact: results.filter((r) => r.status === 'exact').length, multiple: results.filter((r) => r.status === 'multiple').length, none: results.filter((r) => r.status === 'none').length }
    : null;
  const unresolved = results?.filter((row, i) => {
    if (!choice[i] || choice[i] === CHOOSE) return true;
    const p = row.candidates.find((candidate) => candidate.id === choice[i]);
    return !!p && p.packagings.length > 1 && !p.packagings.some((pack) => pack.id === packChoice[i]);
  }).length ?? 0;

  return (
    <div className="min-w-0 rounded-card border border-border bg-surface p-5">
      <h2 className="text-h4 font-semibold text-text">{t('title')}</h2>
      <p className="mt-2 max-w-[70ch] text-small text-text-secondary">{t('text')}</p>

      <div className="mt-4 grid min-w-0 gap-3">
        <Textarea
          label={t('label')}
          hint={t('hint', { max: MAX_LINES })}
          placeholder={t('placeholder')}
          rows={6}
          value={text}
          onChange={(e) => setText(e.target.value)}
          className="[&_textarea]:font-normal [&_textarea]:tabular-nums"
        />
        <div className="flex flex-wrap items-center gap-3">
          <Button size="m" className="whitespace-normal" onClick={() => match(lines)} aria-disabled={loading || !lines.length || undefined} disabled={loading || !lines.length}>
            {loading ? t('loading') : t('match', { count: Math.min(lines.length, MAX_LINES) })}
          </Button>
          <label
            htmlFor={`${uid}-file`}
            className="inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-pill border border-border bg-base px-4 py-2 text-small font-semibold text-accent transition-colors hover:border-accent/40 hover:text-accent-hover has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-accent"
          >
            <Upload aria-hidden size={18} strokeWidth={1.5} />
            {t('file')}
            <input
              id={`${uid}-file`}
              type="file"
              accept=".csv,.txt,.xlsx"
              className="sr-only"
              onChange={(e) => {
                void onFile(e.target.files?.[0]);
                e.target.value = '';
              }}
            />
          </label>
        </div>
        {note ? <p className="text-small text-text-secondary" role="status">{note}</p> : null}
        {error ? <FormStatus kind="error" title={t('errorTitle')}>{t('errorText')}</FormStatus> : null}
        {added !== null ? (
          <FormStatus kind="success" title={t('added', { count: added })} />
        ) : null}
      </div>

      {results && stats ? (
        <div className="mt-8">
          <p className="text-body text-text" role="status">
            {t('stats', { exact: stats.exact, multiple: stats.multiple, none: stats.none })}
          </p>
          <ul className="mt-4 flex flex-col gap-2">
            {results.map((r, i) => {
              const Icon = r.status === 'exact' ? CircleCheck : r.status === 'multiple' ? CircleHelp : CircleAlert;
              const selected = r.candidates.find((candidate) => candidate.id === choice[i]);
              return (
                <li key={`${r.line}-${i}`} className="grid min-w-0 gap-3 rounded-field border border-border bg-base p-4">
                  <div className="flex min-w-0 items-start gap-3">
                    <Icon
                      aria-hidden
                      size={20}
                      strokeWidth={1.5}
                      className={cn('mt-0.5 shrink-0', r.status === 'exact' ? 'text-accent' : r.status === 'multiple' ? 'text-warning' : 'text-text-secondary')}
                    />
                    <div className="min-w-0">
                      <p className="chem-wrap text-body font-semibold tabular-nums text-text">{r.query}</p>
                      <p className="text-small text-text-secondary">
                        {t(`status.${r.status}`)} · {t('qty', { n: r.quantity })}
                      </p>
                    </div>
                  </div>
                  <div className="grid gap-3">
                  <Select
                    label={t('choose')}
                    hideLabel
                    options={[
                      ...(r.status === 'multiple' ? [{ value: CHOOSE, label: t('confirmChoice') }] : []),
                      ...r.candidates.map((c) => ({
                        value: c.id,
                        label: `${c.brand.name} · ${c.catalogNumber} · ${c.name}${c.cas ? ` · CAS ${c.cas}` : ''}`,
                      })),
                      { value: FREE, label: t('asFree') },
                      { value: SKIP, label: t('skip') },
                    ]}
                    value={choice[i] ?? CHOOSE}
                    onChange={(e) => {
                      const value = e.target.value;
                      setChoice((prev) => ({ ...prev, [i]: value }));
                      const p = r.candidates.find((candidate) => candidate.id === value);
                      setPackChoice((prev) => ({ ...prev, [i]: p?.matchedPackagingId ?? (p?.packagings.length === 1 ? p.packagings[0].id : CHOOSE) }));
                    }}
                  />
                  {selected && selected.packagings.length > 1 ? (
                    <Select label={t('choosePackaging')} options={[
                      { value: CHOOSE, label: t('confirmPackaging') },
                      ...selected.packagings.map((pack) => ({ value: pack.id, label: `${pack.label}${pack.catalogNumber ? ` · ${pack.catalogNumber}` : ''}` })),
                    ]} value={packChoice[i] ?? CHOOSE} onChange={(e) => setPackChoice((prev) => ({ ...prev, [i]: e.target.value }))} />
                  ) : null}
                  </div>
                </li>
              );
            })}
          </ul>
          <div className="mt-6 flex flex-wrap items-center gap-3">
            <Button size="m" onClick={addAll} disabled={unresolved > 0}>
              {t('addAll', { count: Object.values(choice).filter((c) => c !== SKIP && c !== CHOOSE).length })}
            </Button>
            <Button variant="ghost" size="m" onClick={() => setResults(null)}>
              {t('cancel')}
            </Button>
          </div>
          {unresolved > 0 ? <p role="status" className="mt-3 text-small text-warning">{t('unresolved', { count: unresolved })}</p> : null}
          <p className="mt-3 text-small text-text-secondary">{t('packagingNote')}</p>
        </div>
      ) : null}
    </div>
  );
}
