(function () {
  var bar = document.getElementById('topbar-inner');
  var nav = document.getElementById('main-nav');
  var menuToggle = document.getElementById('menu-toggle');
  var menuDropdown = document.getElementById('menu-dropdown');
  if (!bar || !nav || !menuToggle || !menuDropdown) {
    return;
  }

  function wrapped() {
    var visible = [];
    for (var i = 0; i < nav.children.length; i += 1) {
      var item = nav.children[i];
      if (getComputedStyle(item).display !== 'none') {
        visible.push(item);
      }
    }
    if (visible.length < 2) {
      return false;
    }
    var firstTop = visible[0].offsetTop;
    for (var j = 1; j < visible.length; j += 1) {
      if (visible[j].offsetTop !== firstTop) {
        return true;
      }
    }
    return false;
  }

  function overflowing() {
    return bar.scrollWidth > bar.clientWidth + 1;
  }

  function closeMenu() {
    menuDropdown.classList.remove('open');
    menuToggle.setAttribute('aria-expanded', 'false');
  }

  function measure() {
    closeMenu();
    bar.classList.remove('mode-categories', 'mode-menu');
    if (wrapped() || overflowing()) {
      bar.classList.add('mode-categories');
      if (overflowing() || wrapped()) {
        bar.classList.remove('mode-categories');
        bar.classList.add('mode-menu');
      }
    }
    bar.classList.add('menu-ready');
  }

  var frame = null;
  function schedule() {
    bar.classList.remove('menu-ready');
    if (frame !== null) {
      cancelAnimationFrame(frame);
    }
    frame = requestAnimationFrame(function () {
      frame = null;
      measure();
    });
  }

  measure();
  window.addEventListener('resize', schedule);
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(schedule);
  }

  menuToggle.addEventListener('click', function () {
    var open = menuDropdown.classList.toggle('open');
    menuToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
  });

  document.addEventListener('click', function (event) {
    if (!bar.contains(event.target)) {
      closeMenu();
    }
  });

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') {
      closeMenu();
    }
  });
})();
