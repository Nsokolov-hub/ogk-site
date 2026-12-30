import type { ComponentProps, ReactNode } from 'react';
import { Link } from '@/i18n/navigation';
import { cn } from '@/lib/cn';

export type ButtonVariant = 'menu' | 'primary' | 'secondary' | 'ghost' | 'card' | 'cardActive';
export type ButtonSize = 's' | 'm' | 'l';

const base =
  'inline-flex min-w-0 max-w-full shrink-0 select-none items-center justify-center gap-2 rounded-pill border text-center whitespace-normal ' +
  'transition-[background-color,color,border-color,transform,opacity] duration-300 active:scale-[0.97] ' +
  'disabled:pointer-events-none disabled:opacity-50 aria-disabled:pointer-events-none aria-disabled:opacity-60';

/** Варианты из UI-кита: кнопка меню, главная CTA, дополнительная CTA, текстовая */
const variants: Record<ButtonVariant, string> = {
  menu: 'border-accent bg-transparent text-accent hover:bg-accent hover:text-text-on-accent',
  primary: 'border-accent bg-accent text-text-on-accent hover:border-accent-hover hover:bg-accent-hover',
  secondary: 'border-border bg-surface text-text hover:border-accent hover:text-accent',
  ghost: 'border-transparent bg-transparent px-0 text-text hover:text-accent',
  // Кнопка карточки товара по эталону: тонкий зелёный контур, скругление 8 px; «В корзине» — заливка
  card: 'rounded-lg border-card-green-line bg-transparent text-card-green hover:bg-card-green-line/12',
  cardActive: 'rounded-lg border-card-green-line bg-card-green-line text-base-deep hover:border-card-green hover:bg-card-green',
};

const sizes: Record<ButtonSize, string> = {
  s: 'min-h-10 px-4 py-2 text-small font-semibold',
  m: 'min-h-12 px-5 py-2 text-body font-semibold',
  l: 'min-h-14 w-full px-6 py-3 text-body font-semibold',
};

export function buttonClasses(variant: ButtonVariant = 'primary', size: ButtonSize = 'm', className?: string) {
  return cn(base, variants[variant], sizes[size], variant === 'ghost' && 'px-0 sm:px-0', className);
}

/** Внутренний маршрут сайта (с учётом локали) или обычная ссылка */
export function isRoute(href: string) {
  return href.startsWith('/') && !href.startsWith('//') && !href.startsWith('/files/') && !href.startsWith('/images/');
}

type Common = {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** Иконка справа от текста */
  icon?: ReactNode;
  /** Иконка слева от текста */
  iconStart?: ReactNode;
  className?: string;
  children: ReactNode;
};

type AsLink = Common & Omit<ComponentProps<'a'>, keyof Common | 'href'> & { href: string };
type AsButton = Common & Omit<ComponentProps<'button'>, keyof Common> & { href?: undefined };

export type ButtonProps = AsLink | AsButton;

export function Button(props: ButtonProps) {
  const { variant = 'primary', size = 'm', icon, iconStart, className, children, ...rest } = props;
  const cls = buttonClasses(variant, size, className);
  const content = (
    <>
      {iconStart}
      <span className="min-w-0 break-words">{children}</span>
      {icon}
    </>
  );

  if (typeof rest.href === 'string') {
    const { href, ...anchor } = rest as Omit<AsLink, keyof Common>;
    if (isRoute(href)) {
      return (
        <Link href={href} className={cls} {...anchor}>
          {content}
        </Link>
      );
    }
    return (
      <a href={href} className={cls} {...anchor}>
        {content}
      </a>
    );
  }

  const { type = 'button', ...button } = rest as Omit<AsButton, keyof Common>;
  return (
    <button type={type} className={cls} {...button}>
      {content}
    </button>
  );
}
