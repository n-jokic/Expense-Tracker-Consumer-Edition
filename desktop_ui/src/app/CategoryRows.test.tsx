import { cleanup, createEvent, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CategoryRows } from './CategoryRows';

afterEach(cleanup);

const items = [
  { id: 'a', category: 'Food', name: 'A' }, { id: 'b', category: 'Food', name: 'B' },
  { id: 'c', category: 'Home', name: 'C' },
];

function open(collapsed: string[] = [], disabled = false) {
  const onOrder = vi.fn();
  const onLayout = vi.fn();
  render(
    <table>
      <CategoryRows items={items} nameOf={(item) => item.name} columns={1} collapsed={collapsed}
                    disabled={disabled} onOrder={onOrder} onLayout={onLayout}>
        {(item, moveButtons) => <td>{`Item ${item.name}`}{moveButtons}</td>}
      </CategoryRows>
    </table>,
  );
  return { onOrder, onLayout };
}

const row = (name: string) => screen.getByText(`Item ${name}`).closest('tr') as HTMLElement;
const heading = (name: string) => screen.getByText(name).closest('tr') as HTMLElement;

// jsdom has no layout: every row is at 0 with height 0, so a clientY of -1 is
// its upper half and 1 is its lower half.
function drag(from: HTMLElement, to: HTMLElement, half: 'upper' | 'lower' = 'lower') {
  fireEvent.dragStart(from, { dataTransfer: { setData: vi.fn() } });
  const over = createEvent.dragOver(to);
  Object.defineProperty(over, 'clientY', { value: half === 'upper' ? -1 : 1 });
  fireEvent(to, over);
  fireEvent.drop(to);
}

it('drops a row at a place in another category', () => {
  const { onOrder } = open();
  drag(row('C'), row('B'), 'upper');
  expect(onOrder).toHaveBeenLastCalledWith('Food', ['a', 'c', 'b']);
  drag(row('C'), row('B'), 'lower');
  expect(onOrder).toHaveBeenLastCalledWith('Food', ['a', 'b', 'c']);
  drag(row('A'), row('B'), 'lower');
  expect(onOrder).toHaveBeenLastCalledWith('Food', ['b', 'a']);
});

it('sends nothing when the place does not change, or while a save runs', () => {
  const { onOrder } = open();
  drag(row('A'), row('A'), 'upper');
  drag(row('A'), row('B'), 'upper');
  drag(row('B'), row('B'), 'lower');
  fireEvent.drop(row('A'));
  expect(onOrder).not.toHaveBeenCalled();
  cleanup();
  const busy = open([], true);
  drag(row('C'), row('B'));
  expect(busy.onOrder).not.toHaveBeenCalled();
});

it('puts a row at the end of a collapsed category', () => {
  const { onOrder } = open(['Food']);
  expect(screen.queryByText('Item A')).toBeNull();
  drag(row('C'), heading('Food (2)'));
  expect(onOrder).toHaveBeenCalledWith('Food', ['a', 'b', 'c']);
});

it('moves and collapses a category', () => {
  const { onLayout } = open(['Home']);
  expect(screen.getByRole('button', { name: 'Move category Food up' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Move category Food down' }));
  expect(onLayout).toHaveBeenLastCalledWith({ group_order: ['Home', 'Food'], collapsed_groups: ['Home'] });
  fireEvent.click(screen.getByRole('button', { name: 'Collapse category Food' }));
  expect(onLayout).toHaveBeenLastCalledWith({ group_order: ['Food', 'Home'], collapsed_groups: ['Home', 'Food'] });
  fireEvent.click(screen.getByRole('button', { name: 'Expand category Home' }));
  expect(onLayout).toHaveBeenLastCalledWith({ group_order: ['Food', 'Home'], collapsed_groups: [] });
});
