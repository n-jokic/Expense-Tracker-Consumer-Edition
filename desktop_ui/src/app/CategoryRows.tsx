import { Fragment, useState, type DragEvent, type ReactNode } from 'react';

export type CategoryLayout = { group_order: string[]; collapsed_groups: string[] };

/** Table rows in category groups. A row can be dragged to any place, also in
 * another category; the ▲ ▼ buttons do the same by keyboard inside a category.
 * Groups can be moved and collapsed. `items` must be sorted by group.
 * `onOrder` gets the new list of ids of the category that changed. */
export function CategoryRows<T extends { id: string; category: string }>({
  items, nameOf, columns, collapsed, disabled, children, onOrder, onLayout,
}: {
  items: T[];
  nameOf: (item: T) => string;
  columns: number;
  collapsed: string[];
  disabled: boolean;
  /** The cells of one row. `moveButtons` goes into the last cell. */
  children: (item: T, moveButtons: ReactNode) => ReactNode;
  onOrder: (category: string, ids: string[]) => void;
  onLayout: (layout: CategoryLayout) => void;
}) {
  const [dragged, setDragged] = useState<T | null>(null);
  // Where a drop would put the row: before `beforeId`, or at the end (null).
  const [target, setTarget] = useState<{ category: string; beforeId: string | null } | null>(null);
  const groups = [...new Set(items.map((item) => item.category))];
  const idsOf = (category: string) =>
    items.filter((item) => item.category === category).map((item) => item.id);

  function place(event: DragEvent, category: string, beforeId: string | null) {
    if (!dragged || disabled) return;
    event.preventDefault();
    if (target?.category !== category || target.beforeId !== beforeId) setTarget({ category, beforeId });
  }

  function overRow(event: DragEvent<HTMLElement>, item: T) {
    const box = event.currentTarget.getBoundingClientRect();
    const ids = idsOf(item.category);
    const next = ids[ids.indexOf(item.id) + 1] ?? null;
    place(event, item.category, event.clientY < box.top + box.height / 2 ? item.id : next);
  }

  function drop(event: DragEvent) {
    event.preventDefault();
    if (dragged && target && !disabled && target.beforeId !== dragged.id) {
      const before = idsOf(target.category);
      const ids = before.filter((id) => id !== dragged.id);
      ids.splice(target.beforeId ? ids.indexOf(target.beforeId) : ids.length, 0, dragged.id);
      if (ids.join() !== before.join()) onOrder(target.category, ids);
    }
    setDragged(null);
    setTarget(null);
  }

  function moveItem(item: T, step: -1 | 1) {
    const ids = idsOf(item.category);
    const from = ids.indexOf(item.id);
    [ids[from], ids[from + step]] = [ids[from + step], ids[from]];
    onOrder(item.category, ids);
  }

  function moveGroup(index: number, step: -1 | 1) {
    const order = [...groups];
    [order[index], order[index + step]] = [order[index + step], order[index]];
    onLayout({ group_order: order, collapsed_groups: collapsed });
  }

  return groups.map((category, groupIndex) => {
    const rows = items.filter((item) => item.category === category);
    const open = !collapsed.includes(category);
    const atEnd = target?.category === category && target.beforeId === null;
    return (
      <tbody key={category} onDrop={drop}>
        <tr className={`group-row${atEnd && !open ? ' drop-below' : ''}`}
            onDragOver={(event) => place(event, category, open ? rows[0].id : null)}>
          <th scope="rowgroup" colSpan={columns}>
            <div className="group-heading">
              <button type="button" disabled={disabled} aria-expanded={open}
                      aria-label={`${open ? 'Collapse' : 'Expand'} category ${category}`}
                      onClick={() => onLayout({
                        group_order: groups,
                        collapsed_groups: open ? [...collapsed, category]
                          : collapsed.filter((name) => name !== category),
                      })}>{open ? '−' : '+'}</button>
              <span>{category} ({rows.length})</span>
              <button type="button" aria-label={`Move category ${category} up`}
                      disabled={disabled || groupIndex === 0}
                      onClick={() => moveGroup(groupIndex, -1)}>▲</button>
              <button type="button" aria-label={`Move category ${category} down`}
                      disabled={disabled || groupIndex === groups.length - 1}
                      onClick={() => moveGroup(groupIndex, 1)}>▼</button>
            </div>
          </th>
        </tr>
        {open && rows.map((item, index) => {
          const isTarget = target?.category === category && target.beforeId === item.id;
          return (
            <tr key={item.id} draggable={!disabled}
                className={`drag-row${isTarget ? ' drop-above' : ''}${atEnd && index === rows.length - 1 ? ' drop-below' : ''}`}
                onDragStart={(event) => {
                  // Firefox starts a drag only if it has data.
                  event.dataTransfer.setData('text/plain', nameOf(item));
                  event.dataTransfer.effectAllowed = 'move';
                  setDragged(item);
                }}
                onDragOver={(event) => overRow(event, item)}
                onDragEnd={() => { setDragged(null); setTarget(null); }}>
              {children(item, (
                <Fragment>
                  <button type="button" aria-label={`Move ${nameOf(item)} up`}
                          disabled={disabled || index === 0}
                          onClick={() => moveItem(item, -1)}>▲</button>
                  <button type="button" aria-label={`Move ${nameOf(item)} down`}
                          disabled={disabled || index === rows.length - 1}
                          onClick={() => moveItem(item, 1)}>▼</button>
                </Fragment>
              ))}
            </tr>
          );
        })}
      </tbody>
    );
  });
}
