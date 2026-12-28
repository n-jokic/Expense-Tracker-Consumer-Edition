import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiClient, SettingsCategory } from '../api/client';
import { CategoriesSection } from './CategoriesSection';

afterEach(cleanup);

const item = (name: string, overrides: Partial<SettingsCategory> = {}): SettingsCategory => ({
  name, subcategories: [], reserved: false, expense_count: 0, recurring_count: 0, budget_count: 0, purchase_count: 0, ...overrides,
});

async function open() {
  const ok = { changed: true, revision: 2, affected_ids: [], message: 'Done.' };
  const client = {
    categories: vi.fn().mockResolvedValue({
      categories: [item('Food', { subcategories: ['Lunch'], expense_count: 3 }), item('Fun', { purchase_count: 1 }),
        item('Uncategorized', { reserved: true })],
      revision: 'rev-1',
    }),
    addCategory: vi.fn().mockResolvedValue(ok), editCategory: vi.fn().mockResolvedValue(ok),
    reorderCategories: vi.fn().mockResolvedValue(ok), deleteCategory: vi.fn().mockResolvedValue(ok),
  };
  render(<CategoriesSection client={client as unknown as ApiClient} csrfToken="csrf" />);
  await screen.findByRole('table', { name: 'Categories' });
  return client;
}

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe('CategoriesSection', () => {
  it('adds and edits a category with its subcategories', async () => {
    const client = await open();
    fill('New category name', 'Coffee');
    fill('Subcategories (comma-separated, optional)', 'Beans, , Cafe');
    click('Add category');
    await waitFor(() => expect(client.addCategory).toHaveBeenCalledWith(
      { name: 'Coffee', subcategories: ['Beans', 'Cafe'] }, 'csrf', 'rev-1', expect.any(String)));
    await screen.findByText('Done.');
    click('Edit Food');
    fill('Name', 'Meals');
    click('Save changes');
    await waitFor(() => expect(client.editCategory).toHaveBeenCalledWith(
      { name: 'Food', new_name: 'Meals', subcategories: ['Lunch'] }, 'csrf', 'rev-1', expect.any(String)));
  });

  it('asks where the data moves before it deletes a used category', async () => {
    const client = await open();
    click('Delete Food');
    expect(screen.getByRole('button', { name: 'Move and delete' })).toBeDisabled();
    fill('Move them to', 'Fun');
    click('Move and delete');
    await waitFor(() => expect(client.deleteCategory).toHaveBeenCalledWith(
      { name: 'Food', move_to: 'Fun' }, 'csrf', 'rev-1', expect.any(String)));
  });

  it('counts a planned purchase as use', async () => {
    await open();
    click('Delete Fun');
    expect(screen.getByRole('button', { name: 'Move and delete' })).toBeDisabled();
    expect(screen.getByRole('form', { name: 'Delete Fun' })).toHaveTextContent('1 planned purchases');
  });

  it('reorders, and leaves the reserved category without actions', async () => {
    const client = await open();
    expect(screen.queryByRole('button', { name: 'Edit Uncategorized' })).toBeNull();
    click('Move Food down');
    await waitFor(() => expect(client.reorderCategories).toHaveBeenCalledWith(
      ['Fun', 'Food', 'Uncategorized'], 'csrf', 'rev-1', expect.any(String)));
  });
});
