(function () {
  var KEY_PREFIX = 'teknologisten_view_';
  var TITLE_PREFIX = 'teknologisten_title_';
  var WINDOW_MS = 7 * 24 * 60 * 60 * 1000;
  var now = Date.now();

  function stampsFor(slug) {
    try {
      var raw = JSON.parse(localStorage.getItem(KEY_PREFIX + slug) || '[]');
      return Array.isArray(raw) ? raw : [];
    } catch (error) {
      return [];
    }
  }

  var current = document.body.getAttribute('data-slug');
  if (current) {
    var title = document.body.getAttribute('data-title') || document.title;
    try {
      localStorage.setItem(TITLE_PREFIX + current, title);
    } catch (error) {
      /* storage unavailable */
    }
    var stamps = stampsFor(current).filter(function (time) {
      return now - time < WINDOW_MS;
    });
    stamps.push(now);
    try {
      localStorage.setItem(KEY_PREFIX + current, JSON.stringify(stamps));
    } catch (error) {
      /* storage unavailable */
    }
  }

  var list = document.getElementById('most-viewed');
  if (!list) {
    return;
  }
  var cutoff = now - WINDOW_MS;
  var ranked = [];
  try {
    for (var index = 0; index < localStorage.length; index += 1) {
      var key = localStorage.key(index);
      if (!key || key.indexOf(KEY_PREFIX) !== 0) {
        continue;
      }
      var slug = key.slice(KEY_PREFIX.length);
      var count = stampsFor(slug).filter(function (time) {
        return time >= cutoff;
      }).length;
      if (count > 0) {
        ranked.push({
          slug: slug,
          title: localStorage.getItem(TITLE_PREFIX + slug) || slug,
          count: count,
        });
      }
    }
  } catch (error) {
    ranked = [];
  }
  ranked.sort(function (a, b) {
    return b.count - a.count || a.title.localeCompare(b.title, 'nb');
  });
  ranked = ranked.slice(0, 6);

  list.textContent = '';
  if (!ranked.length) {
    var empty = document.createElement('li');
    empty.textContent = 'Ingen registrerte visninger ennå';
    list.appendChild(empty);
    return;
  }

  ranked.forEach(function (item) {
    var li = document.createElement('li');
    var link = document.createElement('a');
    link.href = 'artikkel/' + item.slug + '/index.html';
    link.textContent = item.title;
    var count = document.createElement('span');
    count.className = 'view-count';
    count.textContent = ' ' + item.count + (item.count === 1 ? ' visning' : ' visninger');
    li.appendChild(link);
    li.appendChild(count);
    list.appendChild(li);
  });
})();
