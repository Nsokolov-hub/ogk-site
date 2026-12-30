import type { Metadata } from 'next';
import type { Locale } from '@/i18n/routing';

/**
 * SEO-слой: canonical, hreflang и robots для всех страниц по одним правилам (ТЗ 4.3, 4.4, 10.1).
 *
 * - canonical — на себя внутри языка, с номером страницы при пагинации; UTM и служебные параметры его не меняют;
 * - hreflang ru / en / x-default — только у индексируемых страниц, где есть перевод;
 * - EN-страница без перевода: noindex, follow и canonical на русскую версию — полуанглийских страниц
 *   в индексе нет, а переключатель языка всё равно ведёт на ту же страницу (EN-03, EN-05);
 * - index: false — noindex, follow (SEO-07 для товаров с низкой полнотой, служебные страницы).
 */

export const SITE_URL = 'https://www.ogk-chem.ru';
export const SITE_NAME = 'ОГК-ХИМ';
export const SITE_NAME_EN = 'OGK-CHEM';

/**
 * Английские страницы указателя по CAS (/en/cas/…) в индекс не идут (аудит 11.11.2026): это ~49 тыс. шаблонных
 * страниц, которые отличаются от русских только служебным текстом и удваивают обход сайта роботом, а спроса из-за
 * рубежа на домене .ru нет. Страницы открываются и работают, но отдают noindex и canonical на русскую версию
 * и не попадают в Sitemap. true — вернуть как было (hreflang-пара ru/en).
 */
export const CAS_EN_INDEXED = false;

export function localizedPath(locale: Locale | string, path: string) {
  return locale === 'ru' ? path : `/${locale}${path}`;
}

export function absoluteUrl(locale: Locale | string, path: string) {
  return `${SITE_URL}${localizedPath(locale, path)}`;
}

export function pageMetadata(p: {
  locale: Locale;
  /** Путь без локали и query, со слешем на конце: /product/edqm-y0001897-oxcarbazepine-crs/ */
  path: string;
  title: string;
  description: string;
  /** Есть перевод на английский */
  hasEn?: boolean;
  /** false — noindex, follow */
  index?: boolean;
  /** Query, который входит в canonical (только ?page=N, URL-08) */
  canonicalQuery?: string;
  ogType?: 'website' | 'article';
  image?: { url: string; width: number; height: number };
  /** Для статей: даты публикации и обновления в Open Graph */
  article?: { publishedTime: string; modifiedTime: string; authors: string[] };
}): Metadata {
  const { locale, path, hasEn = false, index = true } = p;
  const untranslated = locale !== 'ru' && !hasEn;
  const canonicalLocale = untranslated ? 'ru' : locale;
  const canonicalPath = `${path}${p.canonicalQuery ? `?${p.canonicalQuery}` : ''}`;
  const canonical = localizedPath(canonicalLocale, canonicalPath);
  const noindex = !index || untranslated;

  return {
    title: p.title,
    description: p.description,
    alternates: {
      canonical,
      languages: hasEn && !noindex
        ? { ru: canonicalPath, en: localizedPath('en', canonicalPath), 'x-default': canonicalPath }
        : undefined,
    },
    robots: noindex ? { index: false, follow: true } : undefined,
    openGraph: {
      type: p.ogType ?? 'website',
      url: canonical,
      siteName: locale === 'ru' ? SITE_NAME : SITE_NAME_EN,
      title: p.title,
      description: p.description,
      locale: locale === 'ru' ? 'ru_RU' : 'en_US',
      images: p.image ? [p.image] : [{ url: '/images/home/hero-1.jpg', width: 2880, height: 1728 }],
      ...(p.article
        ? { publishedTime: p.article.publishedTime, modifiedTime: p.article.modifiedTime, authors: p.article.authors }
        : {}),
    },
  };
}

/** Служебные страницы (корзина, поиск, кабинет): noindex, follow; в robots.txt они закрыты (SEO-03) */
export function serviceMetadata(title: string): Metadata {
  return { title, robots: { index: false, follow: true } };
}
