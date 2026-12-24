const oneColumn = new Set(['Onyx', 'Bronzor', 'Kakuna', 'Lapras', 'Meowth', 'Persian', 'Porygon', 'Rhyhorn', 'Scizor', 'Smeargle']);
const names = ['Onyx', 'Bronzor', 'Gengar', 'Azurill', 'Chikorita', 'Ditgar', 'Ditto', 'Glalie', 'Kakuna', 'Lapras', 'Leafish', 'Meowth', 'Persian', 'Pikachu', 'Porygon', 'Rhyhorn', 'Scizor', 'Smeargle'];
const gallery = document.querySelector('#gallery');
const preview = document.querySelector('#preview');

function showPreview(name) {
  const id = name.toLowerCase();
  document.querySelector('#preview-name').textContent = name;
  const image = document.querySelector('#large-image');
  image.src = '/assets/reactive-previews/' + id + '.webp';
  image.alt = name + ' 官方英文简历示例';
  document.querySelector('#preview-pdf').href = 'https://rxresu.me/templates/pdf/' + id + '.pdf';
  const target = '/dashboard/documents?new=resume&template=' + id;
  document.querySelector('#use-template').href = 'https://rxresu.me/auth/register?callbackURL=' + encodeURIComponent(target);
  preview.showModal();
}

for (const name of names) {
  const card = document.createElement('button');
  card.type = 'button';
  const single = oneColumn.has(name);
  card.dataset.layout = single ? 'one' : 'two';
  card.className = 'card';
  card.setAttribute('aria-haspopup', 'dialog');
  const thumb = document.createElement('img');
  thumb.src = '/assets/reactive-previews/' + name.toLowerCase() + '.webp';
  thumb.loading = 'lazy';
  thumb.alt = '';
  const caption = document.createElement('span');
  caption.className = 'caption';
  const title = document.createElement('strong');
  title.textContent = name;
  const category = document.createElement('small');
  category.textContent = single ? '单栏' : '双栏';
  caption.append(title, category);
  card.append(thumb, caption);
  card.addEventListener('click', () => showPreview(name));
  gallery.append(card);
}

document.querySelector('.toolbar').addEventListener('click', event => {
  const choice = event.target.closest('button');
  if (!choice) return;
  for (const button of choice.parentNode.querySelectorAll('button'))
    button.setAttribute('aria-pressed', String(button === choice));
  for (const card of gallery.children)
    card.hidden = choice.dataset.layout !== 'all' && card.dataset.layout !== choice.dataset.layout;
});
document.querySelector('#close').addEventListener('click', () => preview.close());

