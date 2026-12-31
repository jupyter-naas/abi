import { useId, type ReactNode } from 'react';

/** A part of the task: its name and count, an action at the end of that line, then its content. */
export function Section({
  title,
  count,
  action,
  children,
  testId,
  className,
}: {
  title: ReactNode;
  count?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  testId?: string;
  className?: string;
}) {
  const id = useId();
  return (
    <section className={className ? `work-panel-section ${className}` : 'work-panel-section'} aria-labelledby={id} data-testid={testId}>
      <div className="work-panel-section-head">
        <h2 id={id} className="work-panel-section-title">
          {title}
          {count !== undefined && count !== null && <span className="work-panel-count"> {count}</span>}
        </h2>
        {action}
      </div>
      {children}
    </section>
  );
}

/** A name and its value, one per line. */
export function Facts({ items }: { items: readonly ({ id: string; name: ReactNode; value: ReactNode } | null | false)[] }) {
  return (
    <dl className="work-panel-facts">
      {items.map((item) =>
        item ? (
          <div key={item.id}>
            <dt>{item.name}</dt>
            <dd className="own-direction">{item.value}</dd>
          </div>
        ) : null,
      )}
    </dl>
  );
}
