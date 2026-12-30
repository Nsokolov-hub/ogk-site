import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

/**
 * Заголовок секции. Акцентное слово — приём бренда из ТЗ 11.1 («акценты в заголовках»).
 * Подзаголовок — одна строка пояснения под заголовком, действие (если есть) — сразу под ним, слева:
 * так заголовок и ссылка читаются вместе, без пустой середины во всю ширину.
 */
export function SectionHeading({
  id,
  title,
  accent,
  subtitle,
  as: Tag = 'h2',
  action,
  className,
}: {
  id: string;
  title: string;
  accent?: string;
  subtitle?: string;
  as?: 'h1' | 'h2';
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('mb-6 max-w-[760px] lg:mb-8', className)}>
      <Tag id={id} className="text-h2 font-semibold text-text">
        {title}
        {accent ? (
          <>
            {' '}
            <span className="text-accent">{accent}</span>
          </>
        ) : null}
      </Tag>
      {subtitle ? <p className="mt-3 text-body leading-relaxed text-text-secondary">{subtitle}</p> : null}
      {action ? <div className="mt-5">{action}</div> : null}
    </div>
  );
}
