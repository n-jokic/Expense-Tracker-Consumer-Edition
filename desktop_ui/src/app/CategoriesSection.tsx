import { useEffect, useState, type FormEvent } from 'react';
import type { ApiClient, SettingsCategories, SettingsCategory } from '../api/client';
import { ErrorState } from '../components/States';
import { usePlanActions } from './planActions';

const splitNames = (text: string) => text.split(',').map((name) => name.trim()).filter(Boolean);

/** Legacy Categories tab: add, edit, reorder and delete categories. */
export function CategoriesSection({ client, csrfToken }: {
  client: ApiClient;
  csrfToken: string | null;
}) {
  const [data, setData] = useState<SettingsCategories | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [newName, setNewName] = useState('');
  const [newSubs, setNewSubs] = useState('');
  const [editing, setEditing] = useState<string | null>(null);
  const [editName, setEditName] = useState('');
  const [editSubs, setEditSubs] = useState('');
  const [deleting, setDeleting] = useState<SettingsCategory | null>(null);
  const [moveTo, setMoveTo] = useState('');

  async function reload() {
    try {
      setData(await client.categories());
      setLoadError(null);
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'Could not load categories');
    }
  }

  const { busy, error, message, run } = usePlanActions('categories', reload);

  useEffect(() => { void reload(); }, [client]);

  const items = data?.categories ?? [];

  async function add(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !data) return;
    const body = { name: newName.trim(), subcategories: splitNames(newSubs) };
    const result = await run('add', (key) => client.addCategory(body, csrfToken, data.revision, key));
    if (result === 'saved') {
      setNewName('');
      setNewSubs('');
    }
  }

  async function saveEdit(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !data || editing === null) return;
    const body = { name: editing, new_name: editName.trim(), subcategories: splitNames(editSubs) };
    const result = await run(`edit:${editing}`, (key) => client.editCategory(body, csrfToken, data.revision, key));
    if (result !== 'failed') setEditing(null);
  }

  async function confirmDelete(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !data || !deleting) return;
    const body = { name: deleting.name, move_to: usage(deleting) > 0 ? moveTo : null };
    const result = await run(`delete:${deleting.name}`, (key) => client.deleteCategory(body, csrfToken, data.revision, key));
    if (result !== 'failed') setDeleting(null);
  }

  function move(index: number, step: -1 | 1) {
    if (!csrfToken || !data) return;
    const names = items.map((item) => item.name);
    [names[index], names[index + step]] = [names[index + step], names[index]];
    void run('reorder', (key) => client.reorderCategories(names, csrfToken, data.revision, key));
  }

  function openEdit(item: SettingsCategory) {
    setDeleting(null);
    setEditing(item.name);
    setEditName(item.name);
    setEditSubs(item.subcategories.join(', '));
  }

  function openDelete(item: SettingsCategory) {
    setEditing(null);
    setDeleting(item);
    setMoveTo('');
  }

  return (
    <section className="panel" aria-labelledby="categories-heading">
      <h2 id="categories-heading">Categories</h2>
      <p className="muted">Every picker, budget and import uses this list. A rename also changes your existing records.</p>
      <form className="state-card activity-form" aria-label="Add category" onSubmit={add}>
        <label htmlFor="category-new-name">New category name</label>
        <input id="category-new-name" value={newName} maxLength={80} required
               onChange={(event) => setNewName(event.target.value)} />
        <label htmlFor="category-new-subs">Subcategories (comma-separated, optional)</label>
        <input id="category-new-subs" value={newSubs}
               onChange={(event) => setNewSubs(event.target.value)} />
        <button type="submit" disabled={!csrfToken || !data || busy || !newName.trim()}>Add category</button>
      </form>
      {(error ?? loadError) && <ErrorState message={(error ?? loadError) as string} />}
      {message && <p className="state-card" role="status">{message}</p>}
      {editing !== null && (
        <form className="state-card activity-form" aria-label={`Edit ${editing}`} onSubmit={saveEdit}>
          <h3>Edit {editing}</h3>
          <label htmlFor="category-edit-name">Name</label>
          <input id="category-edit-name" value={editName} maxLength={80} required
                 onChange={(event) => setEditName(event.target.value)} />
          <label htmlFor="category-edit-subs">Subcategories (comma-separated)</label>
          <input id="category-edit-subs" value={editSubs}
                 onChange={(event) => setEditSubs(event.target.value)} />
          <button type="submit" disabled={!csrfToken || busy || !editName.trim()}>Save changes</button>
          <button type="button" onClick={() => setEditing(null)}>Cancel</button>
        </form>
      )}
      {deleting && (
        <form className="state-card activity-form" aria-label={`Delete ${deleting.name}`} onSubmit={confirmDelete}>
          <h3>Delete {deleting.name}?</h3>
          {usage(deleting) > 0 ? (
            <>
              <p>{`Used by ${deleting.expense_count} expenses, ${deleting.recurring_count} recurring templates, ${deleting.budget_count} budgets and ${deleting.purchase_count} planned purchases.`}</p>
              <label htmlFor="category-move-to">Move them to</label>
              <select id="category-move-to" value={moveTo} required onChange={(event) => setMoveTo(event.target.value)}>
                <option value="">Choose a category</option>
                {items.filter((item) => item.name !== deleting.name)
                  .map((item) => <option key={item.name}>{item.name}</option>)}
              </select>
            </>
          ) : <p>No data uses this category.</p>}
          <button type="submit" disabled={!csrfToken || busy || (usage(deleting) > 0 && !moveTo)}>
            {usage(deleting) > 0 ? 'Move and delete' : 'Delete category'}
          </button>
          <button type="button" onClick={() => setDeleting(null)}>Cancel</button>
        </form>
      )}
      {items.length > 0 && (
        <div className="table-scroll">
          <table aria-label="Categories">
            <thead>
              <tr><th scope="col">Category</th><th scope="col">Subcategories</th><th scope="col">Actions</th></tr>
            </thead>
            <tbody>
              {items.map((item, index) => (
                <tr key={item.name}>
                  <td>{item.name}{item.reserved && ' (reserved)'}</td>
                  <td>{item.subcategories.join(', ') || '—'}</td>
                  <td>
                    {!item.reserved && (
                      <div className="activity-actions">
                        <button type="button" disabled={busy} aria-label={`Edit ${item.name}`} onClick={() => openEdit(item)}>Edit</button>
                        <button type="button" disabled={busy} aria-label={`Delete ${item.name}`} onClick={() => openDelete(item)}>Delete</button>
                        <button type="button" disabled={busy || index === 0} aria-label={`Move ${item.name} up`} onClick={() => move(index, -1)}>▲</button>
                        <button type="button" disabled={busy || index === items.length - 1} aria-label={`Move ${item.name} down`} onClick={() => move(index, 1)}>▼</button>
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function usage(item: SettingsCategory): number {
  return item.expense_count + item.recurring_count + item.budget_count + item.purchase_count;
}
