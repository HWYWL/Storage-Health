/* Storage-Health 前端（原生 JS，无构建依赖） */
(function () {
  'use strict';

  var LEVEL_TEXT = {
    normal: '良好',
    attention: '注意',
    warning: '警告',
    danger: '危险',
    unknown: '未知'
  };
  var LEVEL_BADGE = {
    normal: 'ok',
    attention: 'amber',
    warning: 'amber',
    danger: 'rose',
    unknown: 'dim'
  };
  var LEVEL_RANK = { unknown: 0, normal: 1, attention: 2, warning: 3, danger: 4 };
  var LEVEL_COLOR = {
    normal: '#22c55e',
    attention: '#f5a524',
    warning: '#f5a524',
    danger: '#f43f5e',
    unknown: '#64748b'
  };
  var KIND_TAG = { hdd: 'hdd', ssd: 'ssd', nvme: 'nvme', emmc: 'emmc', sdcard: 'emmc' };
  var TAG_TEXT = { hdd: 'hdd', ssd: 'ssd', nvme: 'nvme', emmc: 'emmc', sdcard: 'sd' };

  var BADGE_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M12 8v5M12 16.5h.01"/><circle cx="12" cy="12" r="9"/></svg>';
  var OK_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  var ALERT_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17.5h.01"/></svg>';
  var ARROW_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M9 6l6 6-6 6"/></svg>';

  var FILTERS = {
    all: function () { return true; },
    hdd: function (d) { return d.kind === 'hdd'; },
    ssd: function (d) { return d.kind === 'ssd'; },
    nvme: function (d) { return d.kind === 'nvme'; },
    mmc: function (d) { return d.kind === 'emmc' || d.kind === 'sdcard'; }
  };

  var state = {
    data: null,
    filter: 'all',
    loading: false,
    lastFetch: 0,
    timer: null,
    hashOpened: ''
  };

  /* 应用可能被飞牛网关挂在子路径下，接口以 app.js 位置为基准 */
  var BASE_URL = (function () {
    var script = document.currentScript;
    if (script && script.src) {
      return script.src.replace(/[?#].*$/, '').replace(/[^/]*$/, '');
    }
    return location.href.replace(/[?#].*$/, '').replace(/[^/]*$/, '');
  })();

  function $(id) { return document.getElementById(id); }

  function h(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(name, attrs) {
    var el = document.createElementNS('http://www.w3.org/2000/svg', name);
    Object.keys(attrs || {}).forEach(function (key) { el.setAttribute(key, attrs[key]); });
    return el;
  }

  function clear(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function num(value, fallback) {
    return typeof value === 'number' && isFinite(value) ? value : fallback;
  }

  function worst(a, b) {
    return (LEVEL_RANK[b] || 0) > (LEVEL_RANK[a] || 0) ? b : a;
  }

  function splitUnit(text) {
    var match = /^\s*([\d.]+)\s*([A-Za-z%℃]*)\s*$/.exec(text || '');
    if (!match) return { num: text || '--', unit: '' };
    return { num: match[1], unit: match[2] };
  }

  function clockText(ts, withDate) {
    if (!ts) return '--';
    var d = new Date(ts * 1000);
    if (isNaN(d.getTime())) return '--';
    var pad = function (v) { return v < 10 ? '0' + v : String(v); };
    var time = pad(d.getHours()) + ':' + pad(d.getMinutes());
    if (withDate) return pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + time;
    return time;
  }

  function yearsText(hours) {
    if (!hours) return '';
    return (hours / 8760).toFixed(1) + ' 年';
  }

  /* ------------------------------------------------------------ 主题 / 提示 */

  function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    try { localStorage.setItem('storage-health.theme', theme); } catch (e) { /* ignore */ }
    var btn = $('themeBtn');
    if (btn) btn.title = theme === 'dark' ? '切换到浅色' : '切换到深色';
  }

  function initTheme() {
    var current = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
    applyTheme(current);
    var btn = $('themeBtn');
    if (btn) {
      btn.addEventListener('click', function () {
        applyTheme(document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark');
      });
    }
  }

  function toast(title, message, level) {
    var wrap = $('toast-wrap');
    if (!wrap) return;
    var node = h('div', 'toast' + (level && level !== 'normal' ? ' ' + level : ''));
    node.appendChild(h('strong', null, title));
    if (message) node.appendChild(h('span', null, message));
    wrap.appendChild(node);
    setTimeout(function () {
      node.style.opacity = '0';
      node.style.transform = 'translateY(6px)';
      node.style.transition = 'opacity .2s ease, transform .2s ease';
      setTimeout(function () {
        if (node.parentNode) node.parentNode.removeChild(node);
      }, 220);
    }, level === 'danger' ? 7000 : 3800);
  }

  /* ------------------------------------------------------------ 请求 */

  function api(path, options) {
    var opts = options || {};
    var init = { method: opts.method || 'GET', headers: { 'Accept': 'application/json' } };
    if (init.method !== 'GET') {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body || {});
    }
    return fetch(BASE_URL + String(path || '').replace(/^\//, ''), init).then(function (resp) {
      return resp.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (!resp.ok) {
          throw new Error((data && (data.error || data.message)) || ('HTTP ' + resp.status));
        }
        if (data === null) throw new Error('返回数据无法解析');
        return data;
      });
    });
  }

  function setBusy(busy) {
    ['btn-refresh', 'btn-refresh-main', 'railRefresh'].forEach(function (id) {
      var el = $(id);
      if (!el) return;
      el.disabled = busy;
      el.classList.toggle('busy', busy);
    });
  }

  function loadHealth(force) {
    if (state.loading) return Promise.resolve();
    state.loading = true;
    setBusy(true);
    var request = force
      ? api('/api/refresh', { method: 'POST', body: {} })
      : api('/api/health');
    return request.then(function (data) {
      if (!data || data.ok === false) {
        throw new Error((data && (data.error || data.message)) || '服务返回异常');
      }
      state.data = data;
      state.lastFetch = Date.now();
      render(data);
      openFromHash();
      if (force) toast('检测完成', '用时 ' + (num(data.duration, 0) || 0) + ' 秒', 'normal');
    }).catch(function (err) {
      toast('读取存储健康失败', err && err.message ? err.message : String(err), 'danger');
      $('hero-title').textContent = '无法读取存储数据';
      $('hero-desc').textContent = '请确认服务已启动，或查看运行日志';
    }).then(function () {
      state.loading = false;
      setBusy(false);
    });
  }

  /* ------------------------------------------------------------ 渲染入口 */

  function render(data) {
    renderMeta(data);
    renderAlerts(data.alerts || [], data);
    renderHero(data);
    renderDisks(data.disks || []);
    renderArrays(data.arrays || []);
    renderFilesystems(data.filesystems || []);
  }

  function renderMeta(data) {
    var host = data.host || {};
    var hostChip = $('chip-host');
    if (hostChip) hostChip.querySelector('b').textContent = host.hostname || '本机';

    var uptimeChip = $('chip-uptime');
    if (uptimeChip) {
      var up = host.uptime || '--';
      uptimeChip.innerHTML = uptimeChip.innerHTML.replace(/已运行 <b>.*?<\/b>/, '已运行 <b>' + up + '</b>');
    }

    var timeChip = $('chip-time');
    if (timeChip) {
      timeChip.innerHTML = timeChip.innerHTML.replace(/检测于 <b>.*?<\/b>/, '检测于 <b>' + clockText(data.scanned_at, true) + '</b>');
    }

    $('foot-scan').textContent = '上次扫描 ' + clockText(data.scanned_at);
    var ver = data.version ? 'Storage-Health v' + data.version : 'Storage-Health';
    $('ver').textContent = ver;
  }

  /* ------------------------------------------------------------ 总览 */

  function drawTicks(score) {
    var group = $('ticks');
    clear(group);
    var cx = 100, cy = 100, rOut = 92, rIn = 86;
    var start = 135, sweep = 270, n = 56;
    var done = score === null || score === undefined ? 0 : Math.max(0, Math.min(100, score));
    for (var i = 0; i <= n; i++) {
      var a = (start + sweep * i / n) * Math.PI / 180;
      group.appendChild(svgEl('line', {
        x1: (cx + rOut * Math.cos(a)).toFixed(2),
        y1: (cy + rOut * Math.sin(a)).toFixed(2),
        x2: (cx + rIn * Math.cos(a)).toFixed(2),
        y2: (cy + rIn * Math.sin(a)).toFixed(2),
        'class': 'tick' + ((i / n * 100) <= done ? ' on' : '')
      }));
    }
  }

  function renderHero(data) {
    var summary = data.summary || {};
    var counts = summary.counts || {};
    var level = summary.level || 'unknown';
    var score = summary.score;

    drawTicks(score);

    var arc = $('gauge-arc');
    arc.style.strokeDasharray = '0 100';
    var end = $('gArcEnd');
    if (end) end.setAttribute('stop-color', LEVEL_COLOR[level] || LEVEL_COLOR.unknown);
    var target = score === null || score === undefined ? 0 : Math.max(0, Math.min(100, score));
    window.requestAnimationFrame(function () {
      setTimeout(function () { arc.style.strokeDasharray = target + ' 100'; }, 80);
    });

    $('hero-score').textContent = score === null || score === undefined ? '--' : score;

    var titles = {
      normal: '所有存储设备<em class="ok">运行正常</em>',
      attention: '有<em>轻微异常</em>，建议持续观察',
      warning: '发现<em>异常项</em>，建议尽快备份',
      danger: '存在<em class="bad">严重风险</em>，请立即处理',
      unknown: '正在<em>等待</em> SMART 数据'
    };
    var badge = $('hero-badge');
    badge.className = 'badge ' + (LEVEL_BADGE[level] || 'dim');
    badge.innerHTML = (level === 'normal' ? OK_ICON : BADGE_ICON) + LEVEL_TEXT[level];
    $('hero-title').innerHTML = titles[level] || titles.unknown;

    var parts = [];
    if (counts.total) parts.push('共 ' + counts.total + ' 块磁盘');
    if (counts.normal) parts.push(counts.normal + ' 块健康');
    var bad = (counts.warning || 0) + (counts.danger || 0);
    if (bad) parts.push(bad + ' 块异常');
    if (counts.attention) parts.push(counts.attention + ' 块需注意');
    if (counts.unknown) parts.push(counts.unknown + ' 块无法读取');
    var degraded = summary.degraded_arrays || 0;
    if (degraded) parts.push(degraded + ' 个阵列降级');
    var desc = parts.length ? parts.join(' · ') + '。' : '尚未发现物理磁盘。';
    var top = (data.alerts || []).filter(function (item) {
      return item.level === 'danger' || item.level === 'warning';
    })[0];
    if (top) {
      var topText = String(top.text || '');
      if (topText.length > 48) topText = topText.slice(0, 48) + '…';
      desc += topText;
    }
    $('hero-desc').textContent = desc;

    $('stat-disks').textContent = counts.total || 0;
    var subParts = [];
    var subPlain = [];
    if (counts.normal) {
      subParts.push('<span class="ok">正常' + counts.normal + '</span>');
      subPlain.push('正常 ' + counts.normal);
    }
    if (bad) {
      subParts.push('<span class="bad">异常' + bad + '</span>');
      subPlain.push('异常 ' + bad);
    }
    if (counts.unknown) {
      subParts.push('<span>未知' + counts.unknown + '</span>');
      subPlain.push('未知 ' + counts.unknown);
    }
    var subEl = $('stat-disks-sub');
    subEl.innerHTML = subParts.length ? subParts.join('·') : '未发现磁盘';
    subEl.title = subPlain.length ? subPlain.join(' · ') : '未发现磁盘';

    var cap = splitUnit(summary.capacity_text || '');
    $('stat-cap').textContent = cap.num;
    $('stat-cap-unit').textContent = cap.unit;

    if (summary.max_temp) {
      $('stat-temp').textContent = summary.max_temp;
      $('stat-temp-unit').textContent = '℃';
      $('stat-temp-sub').textContent = summary.max_temp_disk || '';
    } else {
      $('stat-temp').textContent = '--';
      $('stat-temp-unit').textContent = '';
      $('stat-temp-sub').textContent = '无温度数据';
    }

    $('stat-arrays').textContent = summary.arrays || 0;
    if (!summary.arrays) {
      $('stat-arrays-sub').textContent = '未使用阵列';
    } else if (degraded) {
      $('stat-arrays-sub').innerHTML = '<span class="bad">' + degraded + ' 个降级</span>';
    } else {
      $('stat-arrays-sub').innerHTML = '<span class="ok">状态正常</span>';
    }
  }

  /* ------------------------------------------------------------ 告警 */

  function groupAlerts(alerts) {
    var map = {};
    var order = [];
    alerts.forEach(function (item) {
      if (!item) return;
      var key = (item.scope || '') + ':' + (item.target || '');
      if (!map[key]) {
        map[key] = { scope: item.scope, target: item.target, level: item.level, items: [], title: item.title };
        order.push(key);
      }
      var group = map[key];
      group.level = worst(group.level, item.level);
      if (item.text && group.items.indexOf(item.text) < 0) group.items.push(item.text);
      if (item.title) group.title = item.title;
    });
    return order.map(function (key) { return map[key]; });
  }

  function renderAlerts(alerts, data) {
    var area = $('alert-area');
    clear(area);
    var groups = groupAlerts(alerts || []).filter(function (g) {
      return g.level !== 'normal';
    });
    if (!groups.length) return;

    var label = h('div', 'section-label', '发现异常 ');
    label.appendChild(h('span', 'count', groups.length));
    area.appendChild(label);

    var list = h('section', 'alerts');
    var disks = (data && data.disks) || [];
    var filesystems = (data && data.filesystems) || [];

    groups.slice(0, 5).forEach(function (group) {
      var card = h('article', 'alert' + (group.level === 'danger' ? ' rose' : ''));
      var ico = h('div', 'ico');
      ico.innerHTML = ALERT_ICON;
      card.appendChild(ico);

      var body = h('div', 'alert-body');
      var head = h('div', 'alert-head');
      var actionLabel = '查看详情';
      var action = null;

      if (group.scope === 'disk') {
        var disk = null;
        for (var i = 0; i < disks.length; i++) {
          if (disks[i].name === group.target) { disk = disks[i]; break; }
        }
        head.appendChild(h('strong', null, disk ? disk.model : (group.target || '')));
        head.appendChild(h('span', 'dev', '/dev/' + group.target));
        if (disk) {
          head.appendChild(h('span', 'dev', disk.kind_text + ' · ' + disk.size_text));
        }
        action = function () { openDisk(group.target); };
      } else if (group.scope === 'filesystem') {
        head.appendChild(h('strong', null, '文件系统 ' + (group.target || '')));
        var fs = null;
        for (var j = 0; j < filesystems.length; j++) {
          if (filesystems[j].mount === group.target) { fs = filesystems[j]; break; }
        }
        if (fs) {
          head.appendChild(h('span', 'dev', fs.fstype));
          head.appendChild(h('span', 'dev', fs.total_text));
        }
        action = function () { scrollToPanel('fs-panel'); };
        actionLabel = '查看使用率';
      } else if (group.scope === 'array') {
        head.appendChild(h('strong', null, 'RAID 阵列 ' + (group.target || '')));
        action = function () { scrollToPanel('array-panel'); };
      } else {
        head.appendChild(h('strong', null, group.title || '系统提示'));
        if (group.target === 'smartctl' && !group.title) {
          head.appendChild(h('span', 'dev', 'smartmontools'));
        }
      }
      body.appendChild(head);

      var items = h('div', 'alert-items');
      group.items.slice(0, 3).forEach(function (text) {
        var item = h('span', 'alert-item');
        item.appendChild(h('i', 'dot'));
        item.appendChild(document.createTextNode(text));
        items.appendChild(item);
      });
      body.appendChild(items);
      card.appendChild(body);

      if (group.scope === 'system' && group.target === 'smartctl') {
        var install = h('button', 'alert-act', '一键安装');
        install.type = 'button';
        install.addEventListener('click', function () { installSmartctl(install); });
        card.appendChild(install);
      } else if (action) {
        var act = h('button', 'alert-act');
        act.type = 'button';
        act.innerHTML = actionLabel + ARROW_ICON;
        act.addEventListener('click', action);
        card.appendChild(act);
      }

      list.appendChild(card);
    });

    area.appendChild(list);
  }

  /* ------------------------------------------------------------ 磁盘 */

  function metricClass(metric) {
    if (metric.level === 'danger') return 'bad';
    if (metric.level === 'warning') return 'warn';
    if (metric.level === 'attention') return 'warn';
    var text = String(metric.value === undefined ? '' : metric.value);
    if (/扇区|错误|CRC|介质|磨损/.test(metric.label || '') && /^0%?$/.test(text)) return 'ok';
    return '';
  }

  function renderDisks(disks) {
    var list = $('disk-list');
    clear(list);

    var env = (state.data && state.data.environment) || {};
    var smartText = env.smartctl
      ? 'smartctl ' + (env.smartctl_version || '') + ' · ' + disks.length + ' 块'
      : '未检测到 smartctl · ' + disks.length + ' 块';
    $('disk-sub').textContent = smartText;

    if (!disks.length) {
      var empty = h('div', 'empty-box');
      empty.appendChild(h('p', null, '没有找到物理磁盘'));
      empty.appendChild(h('span', null, '虚拟磁盘、回环设备不会显示在这里'));
      list.appendChild(empty);
      return;
    }

    var filterFn = FILTERS[state.filter] || FILTERS.all;
    var visible = disks.filter(filterFn);
    if (!visible.length) {
      var none = h('div', 'empty-box');
      none.appendChild(h('p', null, '该类型下没有磁盘'));
      none.appendChild(h('span', null, '切换到「全部」查看所有设备'));
      list.appendChild(none);
      return;
    }

    visible.forEach(function (disk) {
      var level = disk.level || 'unknown';
      var card = h('article', 'disk' + (level === 'normal' ? '' : level === 'danger' ? ' bad' : level === 'unknown' ? ' unk' : ' warn'));
      card.tabIndex = 0;
      card.setAttribute('role', 'button');
      card.addEventListener('click', function () { openDisk(disk.name); });
      card.addEventListener('keydown', function (event) {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          openDisk(disk.name);
        }
      });

      var head = h('div', 'disk-head');
      var tag = h('span', 'tag ' + (KIND_TAG[disk.kind] || 'emmc'));
      tag.textContent = TAG_TEXT[disk.kind] || 'disk';
      head.appendChild(tag);

      var title = h('div', 'disk-title');
      title.appendChild(document.createTextNode(disk.model || '未知型号'));
      title.appendChild(document.createTextNode(' '));
      var sizeSpan = h('span', null, disk.size_text || '');
      title.appendChild(sizeSpan);
      head.appendChild(title);

      var badge = h('span', 'badge ' + (LEVEL_BADGE[level] || 'dim'), LEVEL_TEXT[level] || '未知');
      head.appendChild(badge);
      card.appendChild(head);

      var pathText = [disk.dev, disk.transport_text, disk.size_text].filter(Boolean).join(' · ');
      var path = h('div', 'disk-path', pathText);
      path.title = pathText + (disk.serial ? ' · SN ' + disk.serial : '');
      card.appendChild(path);

      var scoreRow = h('div', 'disk-score');
      var numBox = h('div', 'num ' + (level === 'normal' ? 'ok' : level === 'danger' ? 'bad' : level === 'unknown' ? 'dim' : 'warn'));
      numBox.appendChild(document.createTextNode(disk.score === null || disk.score === undefined ? '--' : disk.score));
      numBox.appendChild(h('small', null, '分'));
      scoreRow.appendChild(numBox);
      scoreRow.appendChild(h('div', 'msg', disk.headline || ''));
      card.appendChild(scoreRow);

      var meter = h('div', 'meter' + (level === 'normal' ? '' : level === 'danger' ? ' bad' : level === 'unknown' ? ' dim' : ' warn'));
      var fill = h('i');
      var width = disk.score === null || disk.score === undefined ? 0 : Math.max(2, Math.min(100, disk.score));
      meter.style.setProperty('--p', width + '%');
      fill.style.width = '0';
      meter.appendChild(fill);
      card.appendChild(meter);

      var metrics = h('div', 'metrics');
      (disk.metrics || []).slice(0, 4).forEach(function (metric) {
        var cell = h('div', 'metric');
        cell.appendChild(h('span', 'k', metric.label || ''));
        var cls = metricClass(metric);
        cell.appendChild(h('span', 'v' + (cls ? ' ' + cls : ''), metric.value === undefined || metric.value === null ? '-' : metric.value));
        metrics.appendChild(cell);
      });
      card.appendChild(metrics);

      var foot = h('div', 'disk-foot');
      foot.appendChild(h('span', 'mini')).appendChild(h('b', null, disk.name));
      var years = yearsText(disk.power_on_hours);
      if (years) foot.appendChild(h('span', 'mini', years));
      if (disk.arrays && disk.arrays.length) {
        disk.arrays.forEach(function (name) {
          foot.appendChild(h('span', 'mini raid', name));
        });
      }
      (disk.mounts || []).slice(0, 2).forEach(function (mount) {
        foot.appendChild(h('span', 'mini', mount.mount + ' ' + mount.percent + '%'));
      });
      foot.appendChild(h('span', 'mini', disk.transport_text || ''));
      card.appendChild(foot);

      list.appendChild(card);
    });

    window.requestAnimationFrame(function () {
      Array.prototype.forEach.call(list.querySelectorAll('.meter'), function (meter) {
        var fill = meter.querySelector('i');
        if (!fill) return;
        var target = meter.style.getPropertyValue('--p') || '0%';
        setTimeout(function () { fill.style.width = target; }, 120);
      });
    });
  }

  /* ------------------------------------------------------------ 阵列 */

  function renderArrays(arrays) {
    var panel = $('array-panel');
    var list = $('raid-list');
    clear(list);
    var badgeBox = $('array-badge');
    clear(badgeBox);

    if (!arrays.length) {
      panel.hidden = true;
      return;
    }
    panel.hidden = false;
    $('array-sub').textContent = 'mdadm · ' + arrays.length + ' 个阵列';

    var degraded = arrays.filter(function (item) { return item.level_tag === 'danger'; }).length;
    if (degraded) {
      badgeBox.appendChild(h('span', 'badge rose', degraded + ' 个降级'));
    } else if (arrays.some(function (item) { return item.level_tag === 'attention'; })) {
      badgeBox.appendChild(h('span', 'badge amber', '同步中'));
    } else {
      badgeBox.appendChild(h('span', 'badge ok', '全部同步'));
    }

    arrays.forEach(function (array) {
      var card = h('article', 'raid');
      var head = h('div', 'raid-head');
      head.appendChild(h('span', 'raid-name', array.dev || array.name || ''));
      head.appendChild(h('span', 'lvl', array.level_text || array.level || 'RAID'));
      var tagCls = array.level_tag === 'danger' ? 'rose' : array.level_tag === 'attention' ? 'amber' : 'ok';
      head.appendChild(h('span', 'badge ' + tagCls, array.state || '未知'));
      card.appendChild(head);

      var grid = h('div', 'raid-grid');
      var size = splitUnit(array.size_text || '');
      var cells = [
        ['容量', size.num, size.unit],
        ['成员', (array.active_devices || 0) + ' / ' + (array.raid_devices || 0), ''],
        ['降级磁盘', String(array.failed_devices || Math.max(0, (array.raid_devices || 0) - (array.active_devices || 0))), '']
      ];
      cells.forEach(function (cell) {
        var box = h('div');
        box.appendChild(h('div', 'rk', cell[0]));
        var rv = h('div', 'rv', cell[1]);
        if (cell[2]) rv.appendChild(h('small', null, cell[2]));
        box.appendChild(rv);
        grid.appendChild(box);
      });
      card.appendChild(grid);

      var foot = h('div', 'raid-foot');
      var members = (array.members || []).map(function (member) {
        return (member.disk ? member.disk + ' · ' : '') + (member.dev || '');
      });
      if (members.length) {
        members.slice(0, 3).forEach(function (text, index) {
          if (index) foot.appendChild(h('span', 'sep', '·'));
          foot.appendChild(h('span', null, text));
        });
      } else {
        foot.appendChild(h('span', null, '无成员信息'));
      }
      if (array.sync) {
        var text = array.sync.action + (array.sync.percent === null || array.sync.percent === undefined
          ? ' 进行中' : ' ' + array.sync.percent + '%');
        foot.appendChild(h('span', 'sep', '·'));
        foot.appendChild(h('span', 'raid-sync', text));
      }
      card.appendChild(foot);
      list.appendChild(card);
    });
  }

  /* ------------------------------------------------------------ 文件系统 */

  function shortDevice(source) {
    var name = String(source || '').replace('/dev/mapper/', '').replace('/dev/', '');
    if (name.length > 26) {
      return name.slice(0, 12) + '…' + name.slice(-6);
    }
    return name;
  }

  function renderFilesystems(filesystems) {
    var list = $('fs-list');
    clear(list);
    $('fs-sub').textContent = filesystems.length + ' 个挂载点';

    if (!filesystems.length) {
      var empty = h('div', 'empty-box');
      empty.appendChild(h('p', null, '没有可显示的文件系统'));
      empty.appendChild(h('span', null, '仅显示真实块设备挂载点，tmpfs / overlay 已过滤'));
      list.appendChild(empty);
      return;
    }

    filesystems.forEach(function (fs) {
      var row = h('div', 'fs-row');
      if (fs.issues && fs.issues.length) {
        row.title = fs.issues.map(function (item) { return item.text; }).join('\n');
      }

      var name = h('div', 'fs-name');
      name.appendChild(h('span', 'mount', fs.mount || ''));
      name.appendChild(h('span', 'typ', fs.fstype || ''));
      row.appendChild(name);

      var dev = h('div', 'fs-dev');
      dev.title = fs.source || '';
      dev.appendChild(document.createTextNode(shortDevice(fs.source)));
      row.appendChild(dev);

      var pct = num(fs.percent, 0);
      var cls = pct >= 95 ? 'bad' : pct >= 80 ? 'warn' : 'ok';
      var usage = h('div', 'fs-usage');
      var bar = h('div', 'fs-bar');
      var fill = h('i', cls);
      fill.style.width = '0';
      bar.appendChild(fill);
      bar.appendChild(h('span', 'thr'));
      usage.appendChild(bar);
      usage.appendChild(h('div', 'fs-pct ' + cls, pct.toFixed(1) + '%'));
      row.appendChild(usage);

      var used = splitUnit(fs.used_text || '');
      var usedCell = h('div', 'fs-num');
      usedCell.appendChild(h('b', null, used.num));
      if (used.unit) usedCell.appendChild(document.createTextNode(' ' + used.unit));
      row.appendChild(usedCell);

      var free = splitUnit(fs.free_text || '');
      var freeCell = h('div', 'fs-num fs-avail');
      freeCell.appendChild(document.createTextNode(free.num + (free.unit ? ' ' + free.unit : '')));
      row.appendChild(freeCell);

      var total = splitUnit(fs.total_text || '');
      var totalCell = h('div', 'fs-num fs-total');
      totalCell.textContent = total.num + (total.unit ? ' ' + total.unit : '');
      row.appendChild(totalCell);

      list.appendChild(row);
    });

    window.requestAnimationFrame(function () {
      Array.prototype.forEach.call(list.querySelectorAll('.fs-bar i'), function (fill, index) {
        var row = fill.closest('.fs-row');
        var pctNode = row ? row.querySelector('.fs-pct') : null;
        var target = pctNode ? pctNode.textContent : '0%';
        setTimeout(function () { fill.style.width = target; }, 100 + index * 40);
      });
    });
  }

  /* ------------------------------------------------------------ 详情弹层 */

  function openDisk(name) {
    var dialog = $('disk-dialog');
    var body = $('dd-body');
    $('dd-title').textContent = '/dev/' + name;
    $('dd-sub').textContent = '正在读取 SMART 数据…';
    clear(body);
    body.appendChild(h('p', 'muted', '加载中…'));
    if (!dialog.open) dialog.showModal();

    api('/api/disk?name=' + encodeURIComponent(name)).then(function (data) {
      if (!data || data.ok === false) throw new Error((data && data.error) || '读取失败');
      renderDetail(data);
    }).catch(function (err) {
      clear(body);
      body.appendChild(h('p', 'muted', '读取详情失败：' + (err.message || err)));
    });
  }

  function detailCell(label, value) {
    var cell = h('div', 'dd-cell');
    cell.appendChild(h('span', null, label));
    cell.appendChild(h('strong', null, value === undefined || value === null || value === '' ? '-' : value));
    return cell;
  }

  function renderDetail(data) {
    var disk = data.disk || {};
    var body = $('dd-body');
    clear(body);
    $('dd-title').textContent = disk.model || disk.dev || '磁盘详情';
    $('dd-sub').textContent = [disk.dev, disk.transport_text, disk.size_text, disk.serial ? 'SN ' + disk.serial : '']
      .filter(Boolean).join(' · ');

    var grid = h('div', 'dd-grid five');
    grid.appendChild(detailCell('健康等级', LEVEL_TEXT[disk.level] || '未知'));
    grid.appendChild(detailCell('健康评分', disk.score === null || disk.score === undefined ? '--' : disk.score + ' 分'));
    grid.appendChild(detailCell('温度', disk.temp ? disk.temp + '℃' : (disk.standby ? '休眠' : '-')));
    grid.appendChild(detailCell('已用寿命', disk.wear_used === null || disk.wear_used === undefined ? '-' : disk.wear_used + '%'));
    grid.appendChild(detailCell('容量', disk.size_text));
    grid.appendChild(detailCell('通电时间', disk.power_on_hours ? disk.power_on_hours + ' 小时' : '-'));
    grid.appendChild(detailCell('通电次数', disk.power_cycles ? disk.power_cycles + ' 次' : '-'));
    grid.appendChild(detailCell('接口', disk.transport_text));
    grid.appendChild(detailCell('固件', disk.firmware));
    grid.appendChild(detailCell('序列号', disk.serial));
    body.appendChild(grid);

    if (disk.issues && disk.issues.length) {
      var section = h('section');
      section.appendChild(h('div', 'dd-section-title', '异常项'));
      var list = h('div', 'issue-list');
      disk.issues.forEach(function (issue) {
        var item = h('div', 'issue' + (issue.level && issue.level !== 'warning' ? ' ' + issue.level : ''));
        item.appendChild(h('span', 'bullet', '!'));
        item.appendChild(h('span', null, issue.text || ''));
        list.appendChild(item);
      });
      section.appendChild(list);
      body.appendChild(section);
    }

    var history = (data.history || []).filter(function (p) { return p && p[1] !== null && p[1] !== undefined; });
    if (history.length >= 2) {
      var spark = h('section');
      var title = h('div', 'dd-section-title', '温度趋势 ');
      title.appendChild(h('span', 'sub', history.length + ' 个采样点'));
      spark.appendChild(title);
      spark.appendChild(buildSparkline(history));
      body.appendChild(spark);
    }

    if (data.attributes && data.attributes.length) {
      var attrSection = h('section');
      var attrTitle = h('div', 'dd-section-title', 'SMART 属性 ');
      attrTitle.appendChild(h('span', 'sub', data.attributes.length + ' 项'));
      attrSection.appendChild(attrTitle);

      var wrap = h('div', 'attr-wrap');
      var table = h('table', 'attr');
      var thead = h('thead');
      var headRow = h('tr');
      ['ID', '属性', '当前', '最差', '阈值', '原始值'].forEach(function (label) {
        headRow.appendChild(h('th', null, label));
      });
      thead.appendChild(headRow);
      table.appendChild(thead);

      var tbody = h('tbody');
      var hotIds = { 5: true, 187: true, 197: true, 198: true, 199: true };
      data.attributes.forEach(function (attr) {
        var tr = h('tr');
        if (hotIds[attr.id] && attr.raw) tr.className = 'hot';
        tr.appendChild(h('td', 'num', attr.id));
        tr.appendChild(h('td', 'name', attr.label ? attr.label + ' · ' + attr.name : attr.name));
        tr.appendChild(h('td', 'num', attr.value === null ? '-' : attr.value));
        tr.appendChild(h('td', 'num', attr.worst === null ? '-' : attr.worst));
        tr.appendChild(h('td', 'num', attr.thresh === null ? '-' : attr.thresh));
        tr.appendChild(h('td', 'num', attr.raw_text === undefined ? '-' : attr.raw_text));
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      wrap.appendChild(table);
      attrSection.appendChild(wrap);
      body.appendChild(attrSection);
    }

    var env = (state.data && state.data.environment) || {};
    if (disk.kind !== 'emmc' && disk.kind !== 'sdcard' && disk.smart_available && env.root) {
      var actions = h('section');
      var actionsTitle = h('div', 'dd-section-title', 'SMART 自检 ');
      actionsTitle.appendChild(h('span', 'sub', '短自检约 2 分钟，长自检数小时'));
      actions.appendChild(actionsTitle);

      var row = h('div', 'actions-row');
      [['short', '开始短自检'], ['long', '开始长自检'], ['abort', '中止自检']].forEach(function (pair) {
        var btn = h('button', 'btn tiny' + (pair[0] === 'short' ? ' primary' : ''), pair[1]);
        btn.type = 'button';
        btn.addEventListener('click', function () { startSelfTest(disk.name, pair[0], btn); });
        row.appendChild(btn);
      });
      actions.appendChild(row);

      if (disk.self_test && (disk.self_test.status || disk.self_test.running)) {
        var text = (disk.self_test.running ? '进行中：' : '最近结果：') + (disk.self_test.status || '');
        if (disk.self_test.hours) text += '（' + disk.self_test.hours + ' 小时前）';
        actions.appendChild(h('p', 'muted', text));
      }
      body.appendChild(actions);
    }

    if (data.raw) {
      var details = document.createElement('details');
      details.className = 'raw-details';
      details.appendChild(h('summary', null, 'smartctl 原始输出'));
      details.appendChild(h('pre', 'raw', data.raw));
      body.appendChild(details);
    } else if (disk.smart_error) {
      body.appendChild(h('p', 'muted', 'SMART：' + disk.smart_error));
    }

    if (disk.mmc) {
      var mmcSection = h('section');
      mmcSection.appendChild(h('div', 'dd-section-title', 'eMMC 寿命信息'));
      var mmcGrid = h('div', 'dd-grid');
      [['Life Time A', disk.mmc.life_a_range], ['Life Time B', disk.mmc.life_b_range],
        ['Pre EOL', disk.mmc.pre_eol_text], ['EXT_CSD Rev', disk.mmc.ext_csd_rev],
        ['生产日期', disk.mmc.date || '-'], ['MID', disk.mmc.manfid || '-']].forEach(function (pair) {
        mmcGrid.appendChild(detailCell(pair[0], pair[1]));
      });
      mmcSection.appendChild(mmcGrid);
      body.appendChild(mmcSection);
    }
  }

  function buildSparkline(history) {
    var width = 640;
    var height = 64;
    var values = history.map(function (point) { return point[1]; });
    var times = history.map(function (point) { return point[0]; });
    var min = Math.min.apply(null, values);
    var max = Math.max.apply(null, values);
    if (max === min) max = min + 1;
    var span = (times[times.length - 1] - times[0]) || 1;

    var svg = svgEl('svg', { viewBox: '0 0 ' + width + ' ' + height, 'class': 'sparkline', preserveAspectRatio: 'none' });
    var points = history.map(function (point, index) {
      var x = (times[index] - times[0]) / span * width;
      var y = height - 8 - ((point[1] - min) / (max - min)) * (height - 16);
      return [x, y];
    });
    var lineD = points.map(function (p, i) { return (i ? 'L' : 'M') + p[0].toFixed(1) + ' ' + p[1].toFixed(1); }).join(' ');
    svg.appendChild(svgEl('path', { d: lineD + ' L' + width + ' ' + height + ' L0 ' + height + ' Z', 'class': 'area' }));
    svg.appendChild(svgEl('path', { d: lineD, 'class': 'line' }));
    return svg;
  }

  function startSelfTest(name, action, btn) {
    if (!name) return;
    btn.disabled = true;
    api('/api/selftest', { method: 'POST', body: { name: name, action: action } })
      .then(function (data) {
        if (!data || data.ok === false) throw new Error((data && data.error) || '自检失败');
        toast('自检指令已下发', data.message || '', 'normal');
        setTimeout(function () { loadHealth(true); }, 4000);
      })
      .catch(function (err) {
        toast('自检失败', err.message || String(err), 'danger');
      })
      .then(function () { btn.disabled = false; });
  }

  /* ------------------------------------------------------------ 其它交互 */

  function installSmartctl(btn) {
    if (btn) { btn.disabled = true; btn.textContent = '正在安装…'; }
    toast('开始安装 smartmontools', '需要应用以 root 权限运行', 'attention');
    api('/api/install-smartctl', { method: 'POST', body: {} })
      .then(function (data) {
        if (!data || data.ok === false) throw new Error((data && (data.error || data.message)) || '安装失败');
        toast('安装完成', '正在重新读取 SMART 数据', 'normal');
        loadHealth(true);
      })
      .catch(function (err) {
        toast('安装失败', err.message || String(err), 'danger');
      })
      .then(function () {
        if (btn) { btn.disabled = false; btn.textContent = '一键安装'; }
      });
  }

  function openLogs() {
    var dialog = $('log-dialog');
    var body = $('log-body');
    body.textContent = '加载中…';
    if (!dialog.open) dialog.showModal();
    api('/api/logs').then(function (data) {
      body.textContent = (data.lines || []).join('\n') || '暂无日志';
      body.scrollTop = body.scrollHeight;
    }).catch(function (err) {
      body.textContent = '读取日志失败：' + (err.message || err);
    });
  }

  function scrollToPanel(id) {
    var node = $(id);
    if (!node || node.hidden) return;
    node.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function setActiveRail(target) {
    Array.prototype.forEach.call(document.querySelectorAll('.rail-btn[data-scroll]'), function (btn) {
      btn.classList.toggle('active', btn.dataset.scroll === target);
    });
  }

  function openFromHash() {
    var match = /^#disk=([a-z0-9]+)$/.exec(location.hash || '');
    if (!match) return;
    if (state.hashOpened === match[1]) return;
    state.hashOpened = match[1];
    openDisk(match[1]);
  }

  function startAutoRefresh() {
    if (state.timer) clearInterval(state.timer);
    state.timer = setInterval(function () {
      if (document.hidden || state.loading) return;
      var dialog = $('disk-dialog');
      if (dialog && dialog.open) return;
      loadHealth(false);
    }, 30000);
  }

  function init() {
    initTheme();

    ['btn-refresh', 'btn-refresh-main', 'railRefresh'].forEach(function (id) {
      var el = $(id);
      if (el) el.addEventListener('click', function () { loadHealth(true); });
    });

    $('btn-logs').addEventListener('click', openLogs);
    $('railLogs').addEventListener('click', openLogs);
    $('log-close').addEventListener('click', function () { $('log-dialog').close(); });
    $('log-reload').addEventListener('click', openLogs);
    $('dd-close').addEventListener('click', function () { $('disk-dialog').close(); });

    Array.prototype.forEach.call(document.querySelectorAll('.filter'), function (btn) {
      btn.addEventListener('click', function () {
        state.filter = btn.dataset.filter || 'all';
        Array.prototype.forEach.call(document.querySelectorAll('.filter'), function (other) {
          other.classList.toggle('on', other === btn);
        });
        if (state.data) renderDisks(state.data.disks || []);
      });
    });

    Array.prototype.forEach.call(document.querySelectorAll('.rail-btn[data-scroll]'), function (btn) {
      btn.addEventListener('click', function () {
        setActiveRail(btn.dataset.scroll);
        scrollToPanel(btn.dataset.scroll);
      });
    });

    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {
        ['disk-dialog', 'log-dialog'].forEach(function (id) {
          var dialog = $(id);
          if (dialog && dialog.open) dialog.close();
        });
      }
    });

    loadHealth(false);
    startAutoRefresh();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
