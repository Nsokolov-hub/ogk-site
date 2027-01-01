import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../api';
import { Button, Checkbox, ErrorBox, Field, Loading, Panel, Select, TextInput, formatDate, useToast } from '../ui';

const PATH = '/competitors/management';

type Policy = { every_days: number; refresh_hours: number; pause_seconds: number; priority: number };
type Quality = { quality_min_rows: number; quality_loss_ratio: number; quality_price_ratio: number; quality_quantity_ratio: number };
type Change = {
  id: string; source: string; kind: string; state: string; observed_at: string; external_id?: string;
  before?: unknown; after?: unknown; details?: unknown;
};
type Run = {
  source: string; lane: string; checked_at: string; complete?: boolean; cancelled?: boolean;
  pages?: number; offers?: number; errors?: number; incomplete?: string; refused?: string;
};
type State = {
  enabled: boolean;
  settings: Policy & Quality & { source_policies: Record<string, Partial<Policy>> };
  sources: Record<string, { name: string; stock_mode: string; stock_enabled: boolean; feed_enabled?: boolean }>;
  configurableSources: string[];
  commands: Record<string, { requested?: string[]; cancelled?: string[] }>;
  refreshSources: string[];
  sourceState: Record<string, { next_discovery_at?: string; next_refresh_at?: string; retry_at?: string; reason?: string; manual_required?: boolean }>;
  running?: { stats: Record<string, { completed_at?: string }> } | null;
  refresh: { running?: { stats: Record<string, { completed_at?: string }> } | null };
  runHistory: Run[];
  changes: Change[];
  issues: Change[];
};
type Submit = (body: Record<string, unknown>) => void;

const KINDS: Record<string, string> = {
  created: 'Новое предложение', feed_observation: 'Получена строка выгрузки', updated: 'Изменение предложения', withdrawn: 'Снятие подтверждения',
  missing: 'Предложение исчезло', expired: 'Подтверждение устарело', price_anomaly: 'Аномальная цена', quantity_anomaly: 'Аномальное количество',
  mass_withdrawal: 'Массовое снятие остатков', catalog_anomaly: 'Сокращение ассортимента',
  invalid_offer: 'Некорректное предложение',
};

function ScheduleForm({ source, current, active, save, busy }: { source: string; current: Policy; active: boolean; save: Submit; busy: boolean }) {
  const [values, setValues] = useState(current);
  const [enabled, setEnabled] = useState(active);
  const fields: { key: keyof Policy; label: string; min: number; max: number; step: number }[] = [
    { key: 'every_days', label: 'Интервал обхода, суток', min: 0.25, max: 30, step: 0.25 },
    { key: 'refresh_hours', label: 'Интервал перепроверки, ч', min: 0.5, max: 24, step: 0.5 },
    { key: 'pause_seconds', label: 'Пауза между запросами, с', min: 2, max: 60, step: 0.1 },
    { key: 'priority', label: 'Приоритет', min: 0, max: 10, step: 1 },
  ];
  return <form className="stack" onSubmit={(event) => { event.preventDefault(); save({ action: 'configure', source, enabled, policy: values }); }}>
    <Checkbox label="Автоматическая проверка включена" checked={enabled} onChange={setEnabled} />
    <div className="form-grid">{fields.map(({ key, label, min, max, step }) => <Field label={label} key={key}>
      <TextInput type="number" value={Number.isNaN(values[key]) ? '' : values[key]} min={min} max={max} step={step} required onChange={(e) => setValues((old) => ({ ...old, [key]: e.target.valueAsNumber }))} />
    </Field>)}</div>
    <Button type="submit" variant="primary" disabled={busy}>Сохранить настройки источника</Button>
  </form>;
}

function QualityForm({ data, save, busy }: { data: Quality; save: Submit; busy: boolean }) {
  const [values, setValues] = useState<Quality>({ quality_min_rows: data.quality_min_rows, quality_loss_ratio: data.quality_loss_ratio, quality_price_ratio: data.quality_price_ratio, quality_quantity_ratio: data.quality_quantity_ratio });
  return <form className="stack" onSubmit={(e) => { e.preventDefault(); save({ action: 'quality', quality: values }); }}>
    <div className="form-grid">
      <Field label="Минимум строк для массовой проверки"><TextInput type="number" min={2} max={10000} required value={values.quality_min_rows} onChange={(e) => setValues({ ...values, quality_min_rows: e.target.valueAsNumber })} /></Field>
      <Field label="Доля исчезнувших предложений" hint="0,35 соответствует 35%"><TextInput type="number" min={0.05} max={1} step={0.01} required value={values.quality_loss_ratio} onChange={(e) => setValues({ ...values, quality_loss_ratio: e.target.valueAsNumber })} /></Field>
      <Field label="Доля отклонения закупочной цены"><TextInput type="number" min={0.05} max={10} step={0.01} required value={values.quality_price_ratio} onChange={(e) => setValues({ ...values, quality_price_ratio: e.target.valueAsNumber })} /></Field>
      <Field label="Изменение количества, в разах"><TextInput type="number" min={2} max={1000} step={0.1} required value={values.quality_quantity_ratio} onChange={(e) => setValues({ ...values, quality_quantity_ratio: e.target.valueAsNumber })} /></Field>
    </div>
    <Button type="submit" disabled={busy}>Сохранить пороги качества</Button>
  </form>;
}

function Details({ change }: { change: Change }) {
  return <details className="diff"><summary>Данные до и после</summary><pre>{JSON.stringify({ 'До': change.before, 'После': change.after, 'Детали': change.details }, null, 2)}</pre></details>;
}

export function SupplierManagement() {
  const [source, setSource] = useState('');
  const [confirm, setConfirm] = useState<string>();
  const client = useQueryClient();
  const toast = useToast();
  const state = useQuery({ queryKey: ['supplier-management', source], queryFn: () => api.get<State>(PATH, { source }), refetchInterval: 30000 });
  const action = useMutation({ mutationFn: (command: Record<string, unknown>) => api.post<{ changed: boolean }>(PATH, command),
    onSuccess: (answer) => { toast(answer.changed ? 'Изменение сохранено.' : 'Состояние уже актуально.'); setConfirm(undefined); void client.invalidateQueries({ queryKey: ['supplier-management'] }); void client.invalidateQueries({ queryKey: ['competitors'] }); },
  });
  const data = state.data;
  const selected = data?.sources[source];
  const scheduler = data?.sourceState[source];
  const policy = data && { every_days: data.settings.every_days, refresh_hours: data.settings.refresh_hours, pause_seconds: data.settings.pause_seconds, priority: 0, ...data.settings.source_policies[source] };
  const named = (id: string) => data?.sources[id]?.name || id;
  return <Panel title="Управление проверками поставщиков" actions={<Button size="sm" onClick={() => void state.refetch()}>Обновить</Button>}>
    <ErrorBox error={state.error || action.error} />
    {!data && !state.error && <Loading />}
    {data && <div className="stack">
      <Field label="Поставщик"><Select value={source} onChange={(e) => setSource(e.target.value)} options={[{ value: '', label: 'Все источники' }, ...Object.entries(data.sources).map(([id, meta]) => ({ value: id, label: meta.name }))]} /></Field>
      {selected && <>
        {scheduler?.manual_required && <p className="warn-box">Требуется ручная проверка доступа. {scheduler.reason}</p>}
        {scheduler?.retry_at && <p>Повтор после {formatDate(scheduler.retry_at)}. {scheduler.reason}</p>}
        {scheduler?.next_discovery_at && <p>Следующий обход: {formatDate(scheduler.next_discovery_at)}</p>}
        {scheduler?.next_refresh_at && <p>Следующая перепроверка: {formatDate(scheduler.next_refresh_at)}</p>}
        <div className="page-actions">
          <Button size="sm" disabled={!selected.stock_enabled || !data.enabled || action.isPending} onClick={() => action.mutate({ action: 'run', source })}>Запустить полный обход</Button>
          <Button size="sm" disabled={!selected.stock_enabled || !data.enabled || !data.refreshSources.includes(source) || action.isPending} onClick={() => action.mutate({ action: 'run', source, lane: 'refresh' })}>Перепроверить остатки</Button>
          {(data.commands.discovery?.requested?.includes(source) || data.running?.stats[source] && !data.running.stats[source].completed_at) && <Button size="sm" disabled={action.isPending} onClick={() => action.mutate({ action: 'cancel', source })}>Отменить обход</Button>}
          {(data.commands.refresh?.requested?.includes(source) || data.refresh.running?.stats[source] && !data.refresh.running.stats[source].completed_at) && <Button size="sm" disabled={action.isPending} onClick={() => action.mutate({ action: 'cancel', source, lane: 'refresh' })}>Отменить перепроверку</Button>}
        </div>
        <div className="stack"><p>Авторизованные файлы поставщика: {selected.feed_enabled ? 'включены' : 'отключены'}</p><Button size="sm" disabled={action.isPending} onClick={() => action.mutate({ action: 'configure', source, feed_enabled: !selected.feed_enabled })}>{selected.feed_enabled ? 'Отключить импорт выгрузок' : 'Разрешить импорт выгрузок'}</Button></div>
        {policy && data.configurableSources.includes(source) && <ScheduleForm key={source + JSON.stringify(policy) + selected.stock_mode} source={source} active={!['paused', 'disabled'].includes(selected.stock_mode)} current={policy} save={action.mutate} busy={action.isPending} />}
      </>}
      <details><summary>Пороги качества данных</summary><QualityForm key={`${data.settings.quality_min_rows}-${data.settings.quality_loss_ratio}-${data.settings.quality_price_ratio}-${data.settings.quality_quantity_ratio}`} data={data.settings} save={action.mutate} busy={action.isPending} /></details>
      <h3>Заблокированные изменения</h3>
      {!data.issues.length && <p className="muted">Ожидающих решения изменений нет.</p>}
      {data.issues.map((change) => <div className="warn-box stack" key={change.id}>
        <strong>{named(change.source)} · {KINDS[change.kind] ?? change.kind}</strong>
        <span>{formatDate(change.observed_at)} · {change.external_id}</span><Details change={change} />
        <div className="page-actions">
          {confirm === change.id ? <><Button size="sm" variant="danger" disabled={action.isPending} onClick={() => action.mutate({ action: 'review', issue_id: change.id, approve: true })}>Подтвердить изменение данных</Button><Button size="sm" variant="ghost" onClick={() => setConfirm(undefined)}>Отмена</Button></> : <Button size="sm" onClick={() => setConfirm(change.id)}>Рассмотреть принятие</Button>}
          <Button size="sm" variant="ghost" disabled={action.isPending} onClick={() => action.mutate({ action: 'review', issue_id: change.id, approve: false })}>Отклонить</Button>
        </div>
      </div>)}
      <details><summary>История запусков</summary><div className="stack">
        {data.runHistory.filter((run) => !source || run.source === source).map((run, i) => <div key={`${run.source}-${run.checked_at}-${i}`}>
          <strong>{named(run.source)} · {run.lane === 'refresh' ? 'Остатки' : 'Каталог'}</strong>
          <p className="muted">{run.checked_at && formatDate(run.checked_at)} · {run.complete ? 'Завершён' : run.cancelled ? 'Отменён' : 'Неполный'} · Страниц: {run.pages ?? 0}, предложений: {run.offers ?? 0}, ошибок: {run.errors ?? 0}. {run.incomplete || run.refused}</p>
        </div>)}
        {!data.runHistory.some((run) => !source || run.source === source) && <p className="muted">История запусков пока пуста.</p>}
      </div></details>
      <details><summary>Последние изменения предложений</summary><div className="stack">
        {!data.changes.length && <p className="muted">Изменений пока нет.</p>}
        {data.changes.map((change) => <div key={change.id}><strong>{named(change.source)} · {KINDS[change.kind] ?? change.kind}</strong><p className="muted">{formatDate(change.observed_at)}</p><Details change={change} /></div>)}
      </div></details>
    </div>}
  </Panel>;
}
