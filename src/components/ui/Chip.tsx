import { Link } from '@/i18n/navigation';
import { cn } from '@/lib/cn';

const base = 'inline-flex min-h-9 min-w-0 max-w-full items-center whitespace-normal break-words rounded-pill border border-border bg-surface-strong px-3 py-2 text-small text-text';

export function Chip({ label, href, className }: { label: string; href?: string; className?: string }) {
  if (href) {
    return (
      <Link href={href} className={cn(base, 'transition-colors hover:text-accent', className)}>
        {label}
      </Link>
    );
  }
  return <span className={cn(base, className)}>{label}</span>;
}
