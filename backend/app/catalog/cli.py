"""Catalog operations until the admin panel has them (ADM-03…06, ADM-10).

    python -m app.catalog.cli seed [--content-only]        — categories, brand pages, substances (+ test products)
    python -m app.catalog.cli recategorize [--all]         — categories by the rules for imported products
    python -m app.catalog.cli reindex                      — rebuild the search index without downtime
    python -m app.catalog.cli index                        — push queued products to the index now
    python -m app.catalog.cli import FILE… --source assortment [--brands …] [--dry-run] [--limit N]
    python -m app.catalog.cli batches                      — import journal
    python -m app.catalog.cli issues BATCH [--xlsx out.xlsx] — errors and conflicts of a batch
    python -m app.catalog.cli rollback BATCH               — undo a batch (IMP-06)
    python -m app.catalog.cli controlled FILE.xlsx|.json   — load the lists of controlled substances (TZ 5.2.1)
    python -m app.catalog.cli sync-brands                  — manufacturer registry from the CRM (flow F5)
    python -m app.catalog.cli misses [--days 30]           — top queries without results (SRCH-12)
    python -m app.catalog.cli setting KEY [JSON]           — read or change a catalog setting
    python -m app.catalog.cli indexnow-sitemap             — queue every Russian address of the Sitemap for IndexNow
    python -m app.catalog.cli cas-names FILE.json [--replace] [--reindex] — Russian names of CAS pages ({cas: name})
    python -m app.catalog.cli index-pilot --brands a,b [--limit N] [--undo] — open cards of these brands for indexing
    python -m app.catalog.cli enrich-usp-enoxaparin [--apply] — reviewed two-card identity; dry run by default
    python -m app.catalog.cli quality-pilot --brands usp,edqm [--limit 25] [--apply] — bounded 20–50-page pilot
    python -m app.catalog.cli assortment-crawl CHECKPOINT.json    — collect public assortment for moderation
    python -m app.catalog.cli assortment-review CHECKPOINT.json… [--apply] — stage new product cards
"""

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select

from app.core.config import settings
from app.core.db import SessionLocal, utcnow


def _seed(args: argparse.Namespace) -> None:
    from app.catalog import seed
    from app.catalog.search import query

    if settings.environment == 'production' and not args.force and not args.content_only:
        raise SystemExit('Тестовые товары не загружаются в production: для структуры и текстов — --content-only')
    with SessionLocal.begin() as db:
        counts = seed.load(db, products_too=not args.content_only)
    query.reset_directory()
    print('Загружено: ' + ', '.join(f'{k} {v}' for k, v in counts.items()))
    _index(argparse.Namespace())
    _refresh_storefront()


def _recategorize(args: argparse.Namespace) -> None:
    from app.catalog.importer import run

    counts = run.recategorize(SessionLocal, only_missing=not args.all,
                              progress=lambda n: print(f'  {n}', file=sys.stderr))
    print(json.dumps(counts, ensure_ascii=False))
    _index(argparse.Namespace())
    _refresh_storefront()


def _refresh_storefront() -> None:
    """The storefront keeps API answers for a few minutes: drop them so the change is visible at once."""
    from app.core import storefront

    if storefront.revalidate_catalog():
        print('Кэш витрины сброшен')


def _index(_args: argparse.Namespace) -> None:
    from app.catalog.search import indexer
    from app.catalog.search.meili import engine

    with SessionLocal.begin() as db:
        indexer.configure(db, engine())
    total = 0
    while True:
        with SessionLocal.begin() as db:
            done = indexer.index_pending(db, engine())
        if not done:
            break
        total += done
    engine().wait()
    print(f'В индекс отправлено: {total}')


def _reindex(_args: argparse.Namespace) -> None:
    from app.catalog.search import indexer
    from app.catalog.search.meili import engine

    total = indexer.reindex_all(SessionLocal, engine(), progress=lambda n: print(f'  {n}', file=sys.stderr))
    print(f'Индекс перестроен: {total} документов')
    _refresh_storefront()


def _import(args: argparse.Namespace) -> None:
    from app.catalog.importer import run

    files = [Path(f) for f in args.files]
    for path in files:
        if not path.is_file():
            raise SystemExit(f'Нет файла: {path}')
    brands = [b.strip() for b in (args.brands or '').split(',') if b.strip()]
    result = run.import_files(SessionLocal, files, source=args.source, dry_run=args.dry_run, brands=brands,
                              limit=args.limit, progress=lambda n: print(f'  строк: {n}', file=sys.stderr))
    print(json.dumps(result, ensure_ascii=False, indent=1))
    if not args.dry_run and not args.no_index:
        _index(argparse.Namespace())
    if not args.dry_run:
        _refresh_storefront()


def _batches(_args: argparse.Namespace) -> None:
    from app.catalog.models import ImportBatch, ImportSource

    with SessionLocal() as db:
        rows = db.execute(select(ImportBatch, ImportSource.code).join(ImportSource)
                          .order_by(ImportBatch.started_at.desc()).limit(30)).all()
        for batch, code in rows:
            counters = ', '.join(f'{k} {v}' for k, v in batch.counters.items())
            print(f'{batch.id}  {batch.started_at:%Y-%m-%d %H:%M}  {code:<12} {batch.status:<11} '
                  f'{"проверка " if batch.dry_run else ""}{batch.file_name}  {counters}')


def _issues(args: argparse.Namespace) -> None:
    from app.catalog.importer import run

    with SessionLocal() as db:
        if args.xlsx:
            count = run.export_issues(db, args.batch, Path(args.xlsx))
            print(f'Выгружено строк: {count} → {args.xlsx}')
            return
        for line in run.issue_summary(db, args.batch):
            print(line)


def _rollback(args: argparse.Namespace) -> None:
    from app.catalog.importer import run

    with SessionLocal.begin() as db:
        print(json.dumps(run.rollback(db, args.batch), ensure_ascii=False))
    _index(argparse.Namespace())
    _refresh_storefront()


def _controlled(args: argparse.Namespace) -> None:
    from app.catalog import controlled
    from app.catalog.importer import run

    entries = controlled.read_register(Path(args.file))
    with SessionLocal.begin() as db:
        count = controlled.load_register(db, entries)
        changed = run.recheck_controlled(db)
    print(f'Записей в перечнях: {count}; изменён признак у товаров: {changed}')
    _index(argparse.Namespace())
    _refresh_storefront()


def _sync_brands(_args: argparse.Namespace) -> None:
    from app.catalog import brands_sync

    print(json.dumps(brands_sync.sync(SessionLocal), ensure_ascii=False))
    _refresh_storefront()


def _cas_pages(_args: argparse.Namespace) -> None:
    from app.catalog import cas_pages

    print(json.dumps(cas_pages.build(SessionLocal), ensure_ascii=False))
    _refresh_storefront()


def _competitors(args: argparse.Namespace) -> None:
    from app.catalog import competitors

    if args.status:
        with SessionLocal() as db:
            print(json.dumps(competitors.status(db), ensure_ascii=False, default=str))
        return
    if args.source and args.source not in competitors.META:
        raise SystemExit('Неизвестный поставщик')
    if args.cancel:
        with SessionLocal.begin() as db:
            cancelled = competitors.cancel_run(db, args.source, args.lane)
        print(json.dumps({'cancelled': cancelled, 'source': args.source, 'lane': args.lane}))
        return
    if not competitors.enabled():
        raise SystemExit('Проверка складов поставщиков выключена: COMPETITOR_STOCK_ENABLED=true в .env или продакшен')
    if (args.source or args.queue_only or args.lane != 'discovery') and not args.now:
        raise SystemExit('Для запуска по указанным параметрам требуется --now')
    if args.now:
        with SessionLocal.begin() as db:
            queued = competitors.request_run(db, args.source, args.lane)
        if args.queue_only or args.lane == 'refresh':
            print(json.dumps({'queued': queued, 'source': args.source, 'lane': args.lane}))
            return
    print(json.dumps(competitors.run_all(SessionLocal), ensure_ascii=False, default=str))
    _refresh_storefront()


def _indexnow_sitemap(_args: argparse.Namespace) -> None:
    import httpx

    from app.catalog import indexnow

    base = (settings.web_url or settings.site_url).rstrip('/')
    with httpx.Client(timeout=120) as client:
        paths = indexnow.sitemap_paths(client, f'{base}/sitemap.xml')
    with SessionLocal.begin() as db:
        added = indexnow.queue(db, paths)
    state = 'отправит воркер' if indexnow.enabled() else 'не отправляются: не production или нет ключа'
    print(f'В Sitemap {len(paths)} русских адресов, в очередь IndexNow добавлено {added} ({state}).')


def _cas_names(args: argparse.Namespace) -> None:
    from app.catalog.settings import get_setting, set_setting

    names = json.loads(Path(args.file).read_text(encoding='utf-8'))
    if not isinstance(names, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in names.items()):
        raise SystemExit('Нужен JSON-объект {"CAS": "Русское название"}')
    clean = {cas.strip(): name.strip() for cas, name in names.items() if cas.strip() and name.strip()}
    from app.catalog import cas_pages
    from app.catalog.search import query

    with SessionLocal.begin() as db:
        before = dict(get_setting(db, 'cas_names_ru') or {})
        current = {} if args.replace else dict(before)
        current.update(clean)
        set_setting(db, 'cas_names_ru', current)
        # The search finds a product by the Russian name of its substance: products whose name is new or changed
        # (with --reindex — of every named substance) go to the queue, the worker sends them to the index.
        changed = sorted(cas for cas in {*before, *current} if before.get(cas) != current.get(cas))
        queued = cas_pages.queue_products(db, sorted(current) if args.reindex else changed)
    query.reset_directory()
    print(f'Русских названий: {len(current)} (из файла {len(clean)}); в очередь поиска: {queued} товаров.')
    _refresh_storefront()


def _index_pilot(args: argparse.Namespace) -> None:
    from app.catalog import pilot

    slugs = [b.strip() for b in args.brands.split(',') if b.strip()]
    with SessionLocal.begin() as db:
        try:
            counts, queued = pilot.undo(db, slugs) if args.undo else pilot.open_cards(db, slugs, args.limit)
        except pilot.UnknownBrands as exc:
            raise SystemExit(str(exc)) from None
    action = 'Возвращено решению по полноте' if args.undo else 'Открыто для индексации'
    print(f'{action}: {sum(counts.values())} ' + json.dumps(counts, ensure_ascii=False) + f'; в очередь IndexNow: {queued}')
    _index(argparse.Namespace())
    _refresh_storefront()


def _index_targeted(ids: list[str]) -> int:
    """Do not drain an unrelated import's queue when updating two reviewed cards or a bounded pilot."""
    from app.catalog.search import indexer
    from app.catalog.search.meili import engine

    search = engine()
    total = 0
    with SessionLocal.begin() as db:
        indexer.ensure_index(db, search)
    while ids:
        with SessionLocal.begin() as db:
            count = indexer.index_pending(db, search, limit=50, product_ids=ids)
        if not count:
            break
        total += count
    search.wait(timeout=120)
    return total


def _enrich_usp(args: argparse.Namespace) -> None:
    from app.catalog.identity import enrich_existing
    from app.core import storefront

    with SessionLocal.begin() as db:
        result = enrich_existing(db, apply=args.apply)
    if result['errors']:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        raise SystemExit(2)
    if args.apply:
        result['indexed'] = _index_targeted([row['id'] for row in result['products']])
        # Product answers have their own tags; indexing here consumes the worker's change queue.
        result['cacheInvalidated'] = storefront.revalidate(
            ['catalog', *(f'product:{row["slug"]}' for row in result['products'])])
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _import_strains(args: argparse.Namespace) -> None:
    from app.catalog.strains import import_reviewed

    content = json.loads(Path(args.file).read_text())
    with SessionLocal() as db:
        result = import_reviewed(db, content['products'])
        if args.apply:
            db.commit()
        else:
            db.rollback()
    if args.apply:
        result['indexed'] = _index_targeted([row['id'] for row in result['products']])
        _refresh_storefront()
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _restore_stock_names(args: argparse.Namespace) -> None:
    from app.catalog.models import Product
    from app.catalog.stock_names import restore_names
    from app.core import storefront

    with SessionLocal() as db:
        ids = restore_names(db)
        products = list(db.scalars(select(Product).where(Product.id.in_(ids))))
        result = {'apply': args.apply, 'count': len(ids), 'examples': [
            {'id': product.id, 'name': product.name_ru or product.name_en, 'article': product.catalog_number}
            for product in products[:20]]}
        slugs = [product.slug for product in products]
        if args.apply:
            db.commit()
        else:
            db.rollback()
    if args.apply:
        result['indexed'] = _index_targeted(ids)
        result['cacheInvalidated'] = all([
            storefront.revalidate(['catalog', *(f'product:{slug}' for slug in slugs[start:start + 999])])
            for start in range(0, len(slugs), 999)])
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _quality_pilot(args: argparse.Namespace) -> None:
    from app.catalog import pilot
    from app.core import storefront

    slugs = [value.strip() for value in args.brands.split(',') if value.strip()]
    try:
        with SessionLocal.begin() as db:
            result = pilot.apply_quality_pilot(db, slugs, args.limit) if args.apply else \
                {**pilot.quality_report(db, slugs, args.limit), 'applied': False}
    except (pilot.UnknownBrands, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    if args.apply:
        result['indexed'] = _index_targeted([row['id'] for row in result['candidates']])
        result['cacheInvalidated'] = storefront.revalidate_catalog()
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _misses(args: argparse.Namespace) -> None:
    from app.catalog.models import SearchMiss

    since = utcnow() - timedelta(days=args.days)
    with SessionLocal() as db:
        rows = db.execute(select(SearchMiss.query, SearchMiss.lang, func.sum(SearchMiss.count))
                          .where(SearchMiss.last_at >= since).group_by(SearchMiss.query, SearchMiss.lang)
                          .order_by(func.sum(SearchMiss.count).desc()).limit(args.limit)).all()
    for query, lang, count in rows:
        print(f'{count:>6}  {lang}  {query}')


def _setting(args: argparse.Namespace) -> None:
    from app.catalog.service import queue_all
    from app.catalog.settings import DEFAULTS, get_setting, set_setting

    if args.key not in DEFAULTS:
        raise SystemExit('Настройки: ' + ', '.join(DEFAULTS))
    with SessionLocal.begin() as db:
        if args.value is None:
            print(json.dumps(get_setting(db, args.key), ensure_ascii=False, indent=1))
            return
        set_setting(db, args.key, json.loads(args.value))
        if args.key in ('hide_controlled', 'index_threshold', 'completeness_weights'):
            from app.catalog.importer.run import refresh_all

            refresh_all(db)
            queue_all(db)
    print('Сохранено.')
    _refresh_storefront()


def _assortment_crawl(args: argparse.Namespace) -> None:
    from app.catalog import assortment_crawl, competitors
    from app.catalog.settings import DEFAULTS, get_setting

    if args.sources:
        sources = list(dict.fromkeys(source.strip() for source in args.sources.split(',') if source.strip()))
        stock = DEFAULTS['competitor_stock']
    else:
        with SessionLocal() as db:
            stock = get_setting(db, 'competitor_stock') or {}
        sources = list(dict.fromkeys(stock.get('sources') or []))
    if not sources or set(sources) - competitors.META.keys():
        raise SystemExit('Укажите настроенные источники каталога')
    brands = {brand.strip() for brand in args.brands.split(',') if brand.strip()}
    if not brands or brands - set(assortment_crawl.BRANDS):
        raise SystemExit('Допустимые бренды: edqm, usp, sigma-aldrich')
    if args.pages is not None and args.pages < 1:
        raise SystemExit('Лимит страниц должен быть положительным')
    try:
        report = assortment_crawl.crawl(Path(args.checkpoint), sources,
                                        [brand for brand in assortment_crawl.BRANDS if brand in brands],
                                        delay=float(args.pause_seconds or stock.get('pause_seconds') or 2),
                                        limit=args.pages, retry_errors=args.retry_errors)
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(report, ensure_ascii=False, indent=2))


def _assortment_review(args: argparse.Namespace) -> None:
    from app.catalog.assortment_crawl import load, summary
    from app.catalog.assortment_review import Candidate, ingest
    from app.catalog.settings import get_setting

    files = [Path(file) for file in args.checkpoints]
    try:
        states = [load(file) for file in files]
        rows = [Candidate(**row) for state in states for row in state['records']]
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise SystemExit(f'Не удалось прочитать результаты обхода: {exc}') from exc
    with SessionLocal.begin() as db:
        sources = set((get_setting(db, 'competitor_stock') or {}).get('sources') or [])
        if unconfigured := {row.source for row in rows} - sources:
            raise SystemExit(f'Источники не настроены: {", ".join(sorted(unconfigured))}')
        report = ingest(db, rows, apply=args.apply)
    report['coverage'] = [summary(state) for state in states]
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    compact_report = {key: value for key, value in report.items() if key not in {'items', 'coverage'}}
    print(json.dumps(compact_report, ensure_ascii=False, indent=2))


def main() -> None:
    import app.models  # noqa: F401
    from app.core.logs import configure_logging

    configure_logging()
    parser = argparse.ArgumentParser(description='Каталог сайта')
    commands = parser.add_subparsers(dest='command', required=True)
    command = commands.add_parser('seed', help='структура каталога и тестовые товары')
    command.add_argument('--content-only', action='store_true', help='только категории, бренды и субстанции')
    command.add_argument('--force', action='store_true')
    command = commands.add_parser('recategorize', help='категории импортированных товаров по правилам')
    command.add_argument('--all', action='store_true', help='и у товаров, где категория уже есть')
    commands.add_parser('index', help='отправить очередь в индекс')
    commands.add_parser('reindex', help='перестроить индекс')
    command = commands.add_parser('import', help='импорт прайса')
    command.add_argument('files', nargs='+')
    command.add_argument('--source', default='assortment')
    command.add_argument('--brands', help='только эти производители, через запятую')
    command.add_argument('--limit', type=int, help='первые N строк')
    command.add_argument('--dry-run', action='store_true', help='предпросмотр без записи товаров')
    command.add_argument('--no-index', action='store_true', help='не отправлять в индекс сразу')
    commands.add_parser('batches', help='журнал партий')
    command = commands.add_parser('issues', help='ошибки и конфликты партии')
    command.add_argument('batch')
    command.add_argument('--xlsx')
    command = commands.add_parser('rollback', help='откатить партию')
    command.add_argument('batch')
    command = commands.add_parser('controlled', help='загрузить перечни подконтрольных веществ')
    command.add_argument('file')
    commands.add_parser('sync-brands', help='реестр производителей из CRM')
    commands.add_parser('cas-pages', help='страницы веществ по CAS из товаров каталога')
    command = commands.add_parser('misses', help='запросы без результатов')
    command.add_argument('--days', type=int, default=30)
    command.add_argument('--limit', type=int, default=50)
    command = commands.add_parser('setting', help='настройка каталога')
    command.add_argument('key')
    command.add_argument('value', nargs='?')
    commands.add_parser('indexnow-sitemap', help='все русские адреса Sitemap — в очередь IndexNow')
    command = commands.add_parser('cas-names', help='русские названия страниц CAS из JSON {cas: название}')
    command.add_argument('file')
    command.add_argument('--replace', action='store_true', help='заменить все, а не дополнить')
    command.add_argument('--reindex', action='store_true', help='переиндексировать товары всех названных веществ')
    command = commands.add_parser('competitors', help='наличие на складах всех настроенных поставщиков')
    command.add_argument('--now', action='store_true', help='не ждать срока, проверить сейчас')
    command.add_argument('--status', action='store_true', help='только показать последнюю проверку')
    command.add_argument('--source', help='код одного поставщика')
    command.add_argument('--lane', choices=('discovery', 'refresh'), default='discovery')
    command.add_argument('--queue-only', action='store_true', help='поставить задачу в очередь, не ждать окончания')
    command.add_argument('--cancel', action='store_true', help='запросить отмену очереди')
    command = commands.add_parser('assortment-crawl', help='обход публичного ассортимента для модерации')
    command.add_argument('checkpoint', help='новый или сохранённый файл обхода')
    command.add_argument('--sources', help='коды источников через запятую, по умолчанию из настроек каталога')
    command.add_argument('--brands', default='edqm,usp,sigma-aldrich', help='слаги брендов через запятую')
    command.add_argument('--pages', type=int, help='пауза после N попыток, оставшиеся страницы сохраняются')
    command.add_argument('--pause-seconds', type=float, help='пауза между запросами к одному сайту, минимум 2 секунды')
    command.add_argument('--retry-errors', action='store_true', help='повторить исчерпанные временные сетевые ошибки')
    command = commands.add_parser('assortment-review', help='поставить отсутствующие карточки на модерацию')
    command.add_argument('checkpoints', nargs='+')
    command.add_argument('--apply', action='store_true', help='записать карточки, по умолчанию только сверка')
    command.add_argument('--report', help='путь к полному JSON со сверкой, конфликтами и охватом обхода')
    command = commands.add_parser('index-pilot', help='открыть карточки брендов для индексации')
    command.add_argument('--brands', required=True, help='слаги брендов через запятую')
    command.add_argument('--limit', type=int, default=10000)
    command.add_argument('--undo', action='store_true', help='вернуть решение полноте карточки')
    command = commands.add_parser('enrich-usp-enoxaparin', help='проверенные название, канал и ампула существующих USP/Sigma')
    command.add_argument('--apply', action='store_true', help='применить; без флага — только JSON-предпросмотр')
    command = commands.add_parser('import-strains', help='загрузить проверенные карточки штаммов из JSON')
    command.add_argument('file')
    command.add_argument('--apply', action='store_true')
    command = commands.add_parser('restore-stock-names', help='названия вместо заглушек по точным предложениям наличия')
    command.add_argument('--apply', action='store_true')
    command = commands.add_parser('quality-pilot', help='отчёт и ограниченный SEO-пилот реальных карточек')
    command.add_argument('--brands', required=True, help='слаги выбранных брендов через запятую')
    command.add_argument('--limit', type=int, choices=range(20, 51), default=25)
    command.add_argument('--apply', action='store_true', help='открыть выбранные карточки; без флага — отчёт')
    args = parser.parse_args()
    handlers = {'seed': _seed, 'recategorize': _recategorize, 'index': _index, 'reindex': _reindex, 'import': _import, 'batches': _batches,
                'issues': _issues, 'rollback': _rollback, 'controlled': _controlled, 'sync-brands': _sync_brands,
                'cas-pages': _cas_pages, 'indexnow-sitemap': _indexnow_sitemap, 'cas-names': _cas_names,
                'index-pilot': _index_pilot, 'competitors': _competitors,
                'assortment-crawl': _assortment_crawl, 'assortment-review': _assortment_review,
                'enrich-usp-enoxaparin': _enrich_usp, 'restore-stock-names': _restore_stock_names,
                'quality-pilot': _quality_pilot, 'import-strains': _import_strains,
                'misses': _misses, 'setting': _setting}
    handlers[args.command](args)


if __name__ == '__main__':
    main()
