/* Datadesk chart runtime (SCOPE.md §2.6 v2).
 *
 * Renders a builder config + data rows with the vendored Observable Plot.
 * Color system: the validated reference palette — categorical slots are
 * assigned in fixed order by first appearance and NEVER cycled: series
 * beyond the cap fold into a gray "Other". Sequential is one hue
 * (blue, light→dark); diverging is blue↔red with a neutral gray midpoint.
 * Every multi-series chart carries a legend; every chart gets hover tips;
 * the host template provides the data-table view (the relief rule for the
 * light-mode contrast WARN, and the accessibility table).
 */
(function (global) {
  "use strict";

  const LIGHT = {
    series: ["#2a78d6", "#eb6834", "#1baf7a", "#eda100",
             "#e87ba4", "#008300", "#4a3aa7", "#e34948"],
    seqLow: "#cde2fb", seqHigh: "#0d366b",
    divLow: "#0d366b", divMid: "#f0efec", divHigh: "#8f1d1d",
    other: "#898781", missing: "#e1e0d9",
    ink: "#0b0b0b", muted: "#898781", grid: "#e1e0d9",
    boundary: "#c3c2b7", surface: "#fcfcfb",
  };
  const DARK = {
    series: ["#3987e5", "#d95926", "#199e70", "#c98500",
             "#d55181", "#008300", "#9085e9", "#e66767"],
    // WIDENED 2026-09-14 so dark carries ten bands as well as light does.
    // A dark-mode ramp runs dark to pale, and this one stopped at
    // #9ec5f4 -- 0.481 of relative luminance against light's 0.706. Ten
    // bands over that separated at 0.045 where light managed 0.068, so
    // the same map was measurably harder to read in dark mode.
    //
    // The room was all at the pale end: the dark ends already sit near
    // the surface and cannot go lower without the sparsest counties
    // merging into the background. Lightened along the same line toward
    // white, so the hue is unchanged and only the reach reaches further.
    seqLow: "#104281", seqHigh: "#d2e4fa",
    divLow: "#9ec5f4", divMid: "#383835", divHigh: "#e66767",
    other: "#898781", missing: "#2c2c2a",
    ink: "#ffffff", muted: "#898781", grid: "#2c2c2a",
    boundary: "#383835", surface: "#1a1a19",
  };

  // Brand themes (validated with the dataviz palette validator, both
  // modes, 2026-08-21 — rerun it before touching any series array):
  //   lnic    — localnewsimpact.org blues (the house default)
  //   mizzou  — MU gold #f1b82d stepped chart-safe, MU crimson
  //   rji     — RJI steel blue #1c5e90, MU-affiliation gold
  //   datadesk — the neutral reference palette
  // Chrome (ink, grid, surfaces) is shared; only series and ramps swap.
  const THEMES = {
    datadesk: {
      light: {
        ...LIGHT,
        points: ["#a31414", "#4a3aa7", "#c2187e", "#eda100", "#6b6b6b"],
      },
      dark: {
        ...DARK,
        points: ["#c23a3a", "#9085e9", "#d55181", "#eda100", "#9a9a9a"],
      },
    },
    lnic: {
      light: {
        ...LIGHT,
        series: ["#00618f", "#eb6834", "#59bbeb", "#eda100",
                 "#e87ba4", "#008300", "#4a3aa7", "#e34948"],
        seqLow: "#d3ecfa", seqHigh: "#003a56",
        divLow: "#003a56", divMid: "#f0efec", divHigh: "#8f1d1d",
        // Dots must not read as another step of the shading ramp, and
        // must survive a mono print. The five slots are PRECISION-indexed
        // (place, block, county, state, tract); `place` and `state` carry
        // 8,863 and 2,090 of the corpus's points, so they take the two
        // most separated colours -- 0.083 and 0.435 relative luminance, a
        // gap of 0.352. The three they replaced spanned 0.205 in total and
        // merged in greyscale.
        points: ["#a31414", "#4a3aa7", "#c2187e", "#eda100", "#6b6b6b"],
      },
      dark: {
        ...DARK,
        series: ["#1d6f9e", "#d95926", "#2f9ecf", "#c98500",
                 "#d55181", "#008300", "#9085e9", "#e66767"],
        seqLow: "#0e4a6d", seqHigh: "#d9effa",
        divLow: "#9fd6f2", divMid: "#383835", divHigh: "#e66767",
        points: ["#c23a3a", "#9085e9", "#d55181", "#eda100", "#9a9a9a"],
      },
    },
    mizzou: {
      light: {
        ...LIGHT,
        series: ["#d9a018", "#a31414", "#2a78d6", "#1baf7a",
                 "#e87ba4", "#008300", "#4a3aa7", "#eb6834"],
        seqLow: "#f7e6bd", seqHigh: "#6b4d05",
        divLow: "#184f95", divMid: "#f0efec", divHigh: "#7a0f0f",
        // Gold is this theme's ramp, so `state` is a light blue instead:
        // same 0.353 greyscale gap from `place`, no collision with the
        // shading underneath.
        points: ["#a31414", "#4a3aa7", "#c2187e", "#59bbeb", "#6b6b6b"],
      },
      dark: {
        ...DARK,
        series: ["#c98500", "#c23a3a", "#3987e5", "#d95926",
                 "#199e70", "#9085e9", "#d55181", "#008300"],
        seqLow: "#5c4304", seqHigh: "#f5e3b3",
        divLow: "#9ec5f4", divMid: "#383835", divHigh: "#e66767",
        points: ["#c23a3a", "#9085e9", "#d55181", "#59bbeb", "#9a9a9a"],
      },
    },
    rji: {
      light: {
        ...LIGHT,
        series: ["#1c5e90", "#d9a018", "#1baf7a", "#eb6834",
                 "#2a78d6", "#e87ba4", "#008300", "#4a3aa7"],
        seqLow: "#d4e5f2", seqHigh: "#0d3350",
        divLow: "#0d3350", divMid: "#f0efec", divHigh: "#8f1d1d",
        points: ["#a31414", "#4a3aa7", "#c2187e", "#d9a018", "#6b6b6b"],
      },
      dark: {
        ...DARK,
        series: ["#2f7cb8", "#c98500", "#199e70", "#d95926",
                 "#3987e5", "#d55181", "#008300", "#9085e9"],
        seqLow: "#123a5c", seqHigh: "#d5e6f4",
        divLow: "#a8cce8", divMid: "#383835", divHigh: "#e66767",
        points: ["#c23a3a", "#9085e9", "#d55181", "#eda100", "#9a9a9a"],
      },
    },
  };
  const DEFAULT_THEME = "lnic";

  // Named taxonomies: a fixed vocabulary whose categories must always
  // appear in the same order with the same colour, whatever a particular
  // chart's volumes are. A taxonomy is never folded into "Other" — the
  // whole point is that the reader can compare the same ten needs across
  // every column.
  //
  // The CIN palette is Tableau's Color Blind 10 (Maureen Stone): two hue
  // families, blues and oranges, and greys, so ten needs read as one set
  // rather than ten unrelated colours -- the full-chroma palette before it
  // read as neon beside the maps (2026-09-27).
  //
  // Light is the palette as published, in its own order: adjacent CVD
  // Delta E 19.5, normal vision 23.8. Dark is the same families with two
  // greys where the published set has four, re-ordered for neighbours
  // (20.7 / 22.0): on the dark surface its four pale greys and grey-blues
  // blurred together. Rerun the dataviz validator before changing a value.
  const TAXONOMIES = {
    cin: {
      order: [
        "Emergencies and Public Safety",
        "Health",
        "Education",
        "Economic Development",
        "Environment and Planning",
        "Transportation Systems",
        "Community Life",
        "Political life",
        "Civic information",
        "Sports",
      ],
      light: ["#1170aa", "#a3acb9", "#c85200", "#a3cce9", "#57606c",
              "#fc7d0b", "#c8d0d9", "#7b848f", "#ffbc79", "#5fa2ce"],
      dark: ["#1170aa", "#c85200", "#5fa2ce", "#8a3800", "#a3cce9",
             "#7b848f", "#ffbc79", "#0b3d66", "#fc7d0b", "#57606c"],
    },
  };

  // Names a taxonomy used to give a category. The CIN codebook V2 shows
  // "Civic Life" as "Community Life"; the stored label is unchanged, and a
  // snapshot taken before the rename still carries the old name.
  const TAXONOMY_ALIASES = {
    cin: { "Civic Life": "Community Life" },
  };

  function taxonomy(name, t) {
    const spec = TAXONOMIES[name];
    if (!spec) return null;
    const dark = t.surface !== LIGHT.surface;
    return { order: spec.order, colors: dark ? spec.dark : spec.light,
             aliases: TAXONOMY_ALIASES[name] || {} };
  }

  // Rows with a taxonomy's old names replaced by the current ones, in the
  // given columns, so an old snapshot reads and colours as a new one.
  function renamedRows(rows, cols, taxa) {
    if (!taxa || !Object.keys(taxa.aliases).length) return rows;
    return rows.map((r) => {
      let out = r;
      for (const c of cols) {
        const to = taxa.aliases[r[c]];
        if (to) { if (out === r) out = { ...r }; out[c] = to; }
      }
      return out;
    });
  }

  // A bar chart's bars as shares of their total. The count stays on the
  // row, so the hover can say both; the share goes in a column of its own
  // so nothing downstream mistakes a fraction for a count.
  const SHARE = "Share";
  function sharesOfTotal(rows, valueColumn) {
    let total = 0;
    for (const r of rows) total += +r[valueColumn] || 0;
    return rows.map((r) => ({
      ...r, [SHARE]: total ? (+r[valueColumn] || 0) / total : 0 }));
  }

  // Categories in a taxonomy's order, so five charts of the ten needs list
  // them in the same places. A value the taxonomy does not hold keeps its
  // place after the ones it does.
  function taxonomyOrder(values, taxa) {
    if (!taxa) return values;
    const known = taxa.order.filter((v) => values.includes(v));
    return known.concat(values.filter((v) => !taxa.order.includes(v)));
  }

  // Series caps per form: adjacent-comparison forms validated to 8;
  // all-pairs forms (scatter, categorical map points) to 3.
  const CAP_ADJACENT = 8;
  const CAP_ALLPAIRS = 3;

  // The one face every chart sets.
  const FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif';

  function theme(name) {
    const modes = THEMES[name] || THEMES[DEFAULT_THEME];
    const stamped = document.documentElement.dataset.theme;
    if (stamped === "dark") return modes.dark;
    if (stamped === "light") return modes.light;
    return matchMedia("(prefers-color-scheme: dark)").matches
      ? modes.dark
      : modes.light;
  }

  function isFiniteNumber(v) {
    return v !== "" && v !== null && !isNaN(v) && isFinite(+v);
  }
  const ISO_DATE = /^\d{4}-\d{2}-\d{2}/;

  // Coerce a column: all-numeric -> numbers, all-ISO-dates -> Dates.
  function coerce(rows, key) {
    const values = rows.map((r) => r[key]).filter((v) => v != null && v !== "");
    if (!values.length) return rows;
    if (values.every(isFiniteNumber)) {
      return rows.map((r) => ({ ...r, [key]: r[key] === "" || r[key] == null ? null : +r[key] }));
    }
    if (values.every((v) => ISO_DATE.test(String(v)))) {
      return rows.map((r) => ({ ...r, [key]: r[key] ? new Date(r[key]) : null }));
    }
    return rows;
  }

  // Fixed-order slot assignment with fold-to-Other beyond the cap.
  function foldSeries(rows, key, cap) {
    const order = [];
    for (const r of rows) {
      const v = r[key];
      if (v != null && v !== "" && !order.includes(v)) order.push(v);
    }
    if (order.length <= cap) return { rows, domain: order, folded: false };
    const keep = new Set(order.slice(0, cap));
    return {
      rows: rows.map((r) => keep.has(r[key]) ? r : { ...r, [key]: "Other" }),
      domain: [...order.slice(0, cap), "Other"],
      folded: true,
    };
  }

  function colorScale(domain, t, folded) {
    const range = domain.map((d, i) =>
      folded && d === "Other" ? t.other : t.series[i % t.series.length]);
    return { domain, range, legend: domain.length > 1 };
  }

  // The most a scale can be read as one. Beyond this the steps are too
  // close to tell apart and the thing has stopped being a scale a reader
  // can follow, so it falls back to distinct hues -- which at least
  // separate.
  const SCALE_STEPS = 9;

  // An ordered scale: None, Very little, Some, Quite a bit, A lot. Those
  // are not five unrelated things, and five unrelated hues say they are.
  // One hue, light to dark, in the order the values appear -- so the
  // segments read as a progression and the legend reads as its scale.
  //
  // The order is the order the values first appear in the data, which is
  // the only statement of it there is: a scale is ordered by what it
  // means, and nothing in a column of text says which end is which.
  function scaleColors(domain, t) {
    if (domain.length < 2 || domain.length > SCALE_STEPS) return null;
    return {
      domain,
      range: quantizeRamp(t.seqLow, t.seqHigh, domain.length),
      legend: true,
    };
  }

  function pad(v, n) {
    return String(v ?? "").replace(/\.0$/, "").padStart(n, "0");
  }

  // Geographic levels, nation → census tract. Nation/state/county ship
  // as single national files; places and tracts load per state, the
  // states derived from the data's GEOID prefixes
  // (infra/fetch_boundaries.sh builds and commits those files).
  const GEO_LEVELS = {
    nation: { file: "nation-10m.json", object: "nation", idLength: 0 },
    states: { file: "states-10m.json", object: "states", idLength: 2 },
    counties: { file: "counties-10m.json", object: "counties", idLength: 5 },
    places: { perState: "places/", idLength: 7 },
    tracts: { perState: "tracts/", idLength: 11 },
  };

  // One request per URL for the page's life -- for the ones that arrive.
  // A rejection is forgotten, or one blip would fail every redraw of
  // every chart that wants the file, resize after resize.
  const geoCache = {};
  function fetchJSON(url) {
    geoCache[url] = geoCache[url] || fetch(url).then((r) => {
      if (!r.ok) throw new Error(url);
      return r.json();
    }).catch((err) => {
      delete geoCache[url];
      throw err;
    });
    return geoCache[url];
  }

  // What a reader is told when a chart does not appear. A boundary file
  // that did not arrive is theirs to hear about; a renderer that threw is
  // ours, and goes to the console with its stack rather than behind the
  // same sentence.
  function unavailable(el, hint) {
    return (err) => {
      el.textContent = /GEOID/.test(String(err))
        ? String(err.message || err)
        : "Boundary data unavailable" + (hint || ".");
    };
  }
  function undrawable(el) {
    return (err) => {
      console.error("datadesk-chart: the chart could not be drawn", err);
      el.textContent = "This chart could not be drawn: " +
        String((err && err.message) || err);
    };
  }

  function toFeatures(topo, objectName) {
    const object = topo.objects[objectName] || Object.values(topo.objects)[0];
    const features = global.topojson.feature(topo, object).features;
    for (const f of features) {
      if (f.id == null && f.properties) f.id = f.properties.GEOID;
    }
    return features;
  }

  // The topology is fetched once (geoCache) but was decoded into features
  // on every redraw -- every resize, every layer switch -- which for the
  // county file is the slowest step short of drawing. Decoded once per
  // file and object; the arrays are read, never changed.
  const featureCache = {};
  function featuresOf(url, topo, objectName) {
    const key = `${url}|${objectName}`;
    featureCache[key] = featureCache[key] || toFeatures(topo, objectName);
    return featureCache[key];
  }

  // Resolve a level's features; ids drive which per-state files load.
  function boundaries(base, level, ids, urls) {
    const spec = GEO_LEVELS[level] || GEO_LEVELS.states;
    if (!spec.perState) {
      // The resolved URL where the page gave us one. It carries the
      // manifest hash, which is both what makes it cacheable for good and
      // what makes it the same URL the page preloads -- built here from a
      // bare directory it was neither, and the file came down twice.
      const url = (urls && urls[level]) || base + spec.file;
      return fetchJSON(url).then((topo) => featuresOf(url, topo, spec.object));
    }
    const states = [...new Set((ids || []).map((id) => id.slice(0, 2)))]
      .filter((s) => /^\d\d$/.test(s));
    if (!states.length) {
      return Promise.reject(new Error(
        "tract/place maps need a joined GEOID column to pick the states"));
    }
    // A STATE WITH NO FILE IS A STATE NOT DRAWN, not a dead map. The
    // per-state files exist for the states the corpus covers; a newsroom
    // over the line in Kansas must not take the Missouri tracts down.
    return Promise.all(
      states.map((s) => fetchJSON(`${base}${spec.perState}${s}.json`)
        .then((topo) => featuresOf(`${base}${spec.perState}${s}.json`, topo, level))
        .catch((err) => {
          console.warn(`datadesk-chart: no ${level} file for state ${s}`, err);
          return [];
        }))
    ).then((sets) => sets.flat());
  }

  // Which features a map frames: an explicit list (the places step's
  // counties), a focus code (a county frames its whole state; a state
  // frames itself), or `auto(features)` when neither is given. The story
  // map and the flow map had this twice; they differ only in what an id
  // is (`idOf`) and in what auto means.
  function framedBy(features, focus, chosen, idOf, auto) {
    if (chosen.length) {
      const wanted = new Set(chosen);
      return features.filter((f) => wanted.has(idOf(f)));
    }
    if (/^\d{5}$/.test(focus)) {
      return features.filter((f) => String(f.id).slice(0, 2) === focus.slice(0, 2));
    }
    if (/^\d{2}$/.test(focus)) {
      return features.filter((f) => String(f.id).slice(0, 2) === focus);
    }
    return auto(features);
  }

  function baseMarks(Plot, t) {
    return [Plot.gridY({ stroke: t.grid, strokeOpacity: 1 })];
  }

  // How wide the chart may draw. `render` empties the element before it
  // measures, so an element whose width comes from its own content reports
  // nothing -- and the old `|| 640` turned that into a chart drawn at 640px
  // in a pane twice that wide, silently, in every preview. Climb until
  // something has a width of its own; that ancestor is the column the chart
  // is meant to fill. Subtract padding at each level so the answer is room to
  // draw in, not the box around it.
  function roomFor(el) {
    for (let node = el; node; node = node.parentElement) {
      const box = getComputedStyle(node);
      const room = node.clientWidth
        - (parseFloat(box.paddingLeft) || 0)
        - (parseFloat(box.paddingRight) || 0);
      if (room > 0) return room;
    }
    return 640;
  }

  function render(el, config, rows, opts) {
    const t = theme(config.theme);
    el.textContent = "";
    const Plot = global.Plot;
    const width = Math.max(320, roomFor(el));
    const kind = config.kind || "table";
    // The story map's payload is an object of layers, not a row array;
    // every other form takes rows and needs at least one.
    // The three map kinds carry an object -- points, areas, layers -- not
    // a list of rows, so their emptiness is theirs to judge.
    const objectPayload = kind === "storymap" || kind === "outletmap" || kind === "layermap"
      || kind === "civicarea" || kind === "coveragemap" || kind === "swipemap"
      // Newsrooms, holders and what they are counted in: an object too.
      || kind === "ownersankey";
    if (!objectPayload && (!rows || !rows.length)) {
      el.textContent = "No data.";
      return;
    }

    if (kind === "table")
      return renderTable(el, rows, opts && opts.credits, null, null, config);
    if (kind === "roster")
      return renderRoster(el, config, rows, opts, t);
    if (kind === "choropleth" || kind === "points") {
      return renderMap(el, config, rows, opts, t, width);
    }
    if (kind === "locator") {
      return renderLocator(el, config, rows, opts, t, width);
    }
    // An outlet map is a story map of the registry: the same renderer and
    // the same style rules, its own colours and rings (docs/OUTLET_MAP.md).
    if (kind === "storymap" || kind === "outletmap")
      return renderStoryMap(el, config, rows, opts, t, width);
    // Newsrooms and coverage with Census layers over them: the story
    // map's renderer under a switch (docs/LAYERED_MAP.md).
    if (kind === "layermap") return renderLayerMap(el, config, rows, opts, t, width);
    // A civic interest area, its coverage density, and a swipe of the two
    // (docs/CIVIC_INTEREST_MAPS.md): finished figures, drawn as they arrive.
    if (kind === "civicarea") return renderCivicMap(el, config, rows, opts, t, width, "area");
    if (kind === "coveragemap") return renderCivicMap(el, config, rows, opts, t, width, "coverage");
    if (kind === "swipemap") return renderSwipe(el, config, rows, opts, t, width);
    if (kind === "donut") return renderDonut(el, config, rows, t, width);
    if (kind === "chord") return renderChord(el, config, rows, t, width);
    if (kind === "sankey") return renderSankey(el, config, rows, t, width);
    // Who held each newsroom, year by year (docs/OWNERSHIP_OVER_YEARS.md).
    if (kind === "ownersankey") return renderOwnerSankey(el, config, rows, t, width);
    if (kind === "arc") return renderArc(el, config, rows, t, width);
    if (kind === "flowmap")
      return renderFlowMap(el, config, rows, opts, t, width);

    const x = config.x, y = config.y, series = config.series;
    if (!x || !y) { el.textContent = "Pick the x and y columns."; return; }
    rows = coerce(coerce(rows.slice(), y), x);

    let domain = [], folded = false;
    let color;
    const taxa = series ? taxonomy(config.taxonomy, t) : null;
    if (taxa) rows = renamedRows(rows, [series], taxa);
    // With no series a bar chart's taxonomy is its categories': the bars
    // take its names and, unless ordered by value, its order.
    const barTaxa = kind === "bar" && !series ? taxonomy(config.taxonomy, t) : null;
    if (barTaxa) rows = renamedRows(rows, [x], barTaxa);
    // Shares of the total are a bar chart's with no series; a stack has
    // "percent", which is a share of each column instead.
    const shares = kind === "bar" && !series && config.shares === true;
    if (shares) rows = sharesOfTotal(rows, y);
    const value = shares ? SHARE : y;
    if (taxa) {
      // Every category in the taxonomy's order, present in the data or
      // not, so the legend and the stack read the same on every chart.
      const seen = new Set(rows.map((r) => r[series]));
      domain = taxa.order.filter((v) => seen.has(v));
      const extra = [...seen].filter(
        (v) => v != null && v !== "" && !taxa.order.includes(v));
      const range = domain.map((v) => taxa.colors[taxa.order.indexOf(v)]);
      // A value outside the taxonomy is a data problem, shown as such.
      domain.push(...extra);
      range.push(...extra.map(() => t.other));
      color = { domain, range, legend: domain.length > 1 };
    } else if (series) {
      ({ rows, domain, folded } = foldSeries(
        rows, series, kind === "scatter" ? CAP_ALLPAIRS : CAP_ADJACENT));
      // A scale is never folded into "Other": a bucket at the end of a
      // progression is not a step of it, and the fold would put one
      // there.
      color =
        (!folded && config.series_scale === "sequential"
          ? scaleColors(domain, t)
          : null) || colorScale(domain, t, folded);
    }
    const stroke1 = t.series[0];
    const marks = baseMarks(Plot, t);
    const horizontal = kind === "bar" && config.horizontal;
    const common = { tip: true };
    const sort = config.sort === "y"
      ? (horizontal ? { y: "-x" } : { x: "-y" })
      : undefined;

    let marginRight;
    if (kind === "bar") {
      // Ordering is set through the scale domain above, not per-mark, so
      // a percent stack can order by total rather than by segment.
      // Off puts them side by side: the bars are grouped rather than
      // stacked, which moves the category to a facet axis and every
      // decision about scales below with it.
      const grouped = !!series && config.stacked === false;
      // A STACK'S DIVIDER is a hairline, not a gap. The half-pixel gap
      // showed the page through it -- white in light mode and a black rule
      // between every segment in dark, where touching colours read as one
      // blob. Light keeps a fine seam in the surface colour; dark takes a
      // neutral grey hairline, which separates without drawing a black cut.
      const stacked = !!series && config.stacked !== false;
      const divider = !stacked
        ? { inset: 0.5 }
        : t.surface === LIGHT.surface
          ? { inset: 0, stroke: t.surface, strokeWidth: 0.5 }
          : { inset: 0, stroke: "#5c5c58", strokeWidth: 1 };
      const enc = horizontal
        ? { y: x, x: value, fill: series || stroke1, ...divider }
        : { x, y: value, fill: series || stroke1, sort, ...divider };
      // The hover names the count the share was worked out from.
      if (shares) enc.channels = { [y]: y };
      // Plot stacks each column in that column's own row order, so the
      // segments would sit in a different sequence per category. Pinning
      // the order to the colour domain makes the stack readable across
      // columns: the same need is always the same band.
      if (series) enc.order = domain;
      if (grouped) {
        // Side by side: the category becomes the facet, and the series
        // are the bands inside each one.
        enc[horizontal ? "fy" : "fx"] = enc[horizontal ? "y" : "x"];
        enc[horizontal ? "y" : "x"] = series;
        // `order` is a stack option and there is no stack; `sort` would
        // rank the bands by value inside each facet separately, so the
        // same series would sit in a different place in every one. The
        // colour domain orders them instead, which is what keeps a stack
        // readable across columns for the same reason.
        delete enc.order;
        delete enc.sort;
      }
      // "percent" turns a stack into a composition: each column fills the
      // axis and the series read as shares.
      if (config.stack === "percent" && series) {
        enc.offset = "expand";
      }
      // A stacked segment is part of a whole, so the hover says both what
      // it is and what it is of.
      if (series && config.stacked !== false) {
        shareInTip(enc, rows, x, y, horizontal ? "x" : "y");
      }
      // `common` first: it carries `tip: true`, and spread last it
      // overwrote the tip options a percent stack sets above -- so the
      // line saying what the share is a share of appeared beside the
      // fraction it replaces rather than instead of it.
      marks.push((horizontal ? Plot.barX : Plot.barY)(rows, { ...common, ...enc, rx: 2 }));
      // A share is read off the bar, not the axis: in print there is no
      // hover, and a bar of 2% and one of 3% look the same against a grid.
      if (shares) {
        const text = (r) => `${(100 * r[SHARE]).toFixed(1)}%`;
        marks.push(Plot.text(rows, horizontal
          ? { y: x, x: SHARE, text, dx: 4, textAnchor: "start", fill: t.ink }
          : { x, y: SHARE, text, dy: -7, fill: t.ink }));
        if (horizontal) marginRight = 48;
      }
      marks.push(horizontal ? Plot.ruleX([0], { stroke: t.boundary }) : Plot.ruleY([0], { stroke: t.boundary }));
    } else if (kind === "line" || kind === "area") {
      const enc = { x, y, ...common };
      if (series) enc.stroke = series; else enc.stroke = stroke1;
      if (kind === "area") {
        const area = { x, y, fillOpacity: 0.25 };
        if (series) { area.fill = series; area.order = domain; }
        else area.fill = stroke1;
        marks.push(Plot.areaY(rows, area));
        // Stacked bands are parts of a whole, the same as a stacked bar's
        // segments, so the hover says the value and its share of that
        // date's total. One series is not a composition and gets neither.
        if (series) shareInTip(enc, rows, x, y, "y");
      }
      marks.push(Plot.line(rows, { ...enc, strokeWidth: 2 }));
      // Selective direct labels: line-end names when few series.
      if (series && domain.length >= 2 && domain.length <= 4) {
        marks.push(Plot.text(rows, Plot.selectLast({
          x, y, z: series, text: series, dx: 6, textAnchor: "start", fill: t.ink,
        })));
        marginRight = 12 + 7 * Math.max(...domain.map((d) => String(d).length));
      }
      marks.push(Plot.ruleY([0], { stroke: t.boundary }));
    } else if (kind === "scatter") {
      const enc = { x, y, r: 4, ...common };
      if (series) enc.fill = series; else enc.fill = stroke1;
      if (config.size) {
        rows = coerce(rows, config.size);
        enc.r = config.size;
      }
      // 2px surface ring separates overlapping marks.
      marks.push(Plot.dot(rows, { ...enc, stroke: t.surface, strokeWidth: 1 }));
    } else {
      el.textContent = "Unknown chart kind: " + kind;
      return;
    }

    const percentStack = kind === "bar" && config.stack === "percent" && series;
    // Either way the value axis counts in percent.
    const percentAxis = percentStack || shares;
    // Charts meant to be read against each other need one value axis, and
    // each would otherwise end at its own largest bar. Given as the axis
    // reads: a percent for shares, a count otherwise. A stack of shares
    // always ends at 100%.
    const axisMax = kind === "bar" && !percentStack ? parseFloat(config.axis_max) : NaN;
    // A percent axis is already in percent, so the number goes in as given.
    const valueDomain = axisMax > 0 ? [0, axisMax] : null;
    let xScale = { label: config.xlabel || undefined, tickSize: 0 };
    let yDomain;
    let fxDomain;
    let fyDomain;
    let marginLeft;
    let marginBottom;
    let height = 420;
    if (kind === "bar") {
      // Where the category ends up. Stacked, it is the band axis -- y
      // when the bars run horizontally, x when they stand up. Side by
      // side, it is the facet axis instead, and the series takes the band.
      //
      // This ordering was written onto the band axis either way, so a
      // grouped chart set the x domain to a list of counties while every
      // bar's x was a CIN need. No bar fell inside the domain and none
      // drew: axes, a grid, a baseline and nothing else. The line that
      // chose the axis read `horizontal ? x : x`, which is the same
      // answer twice.
      const grouped = !!series && config.stacked === false;
      let order = [];
      for (const r of rows) if (!order.includes(r[x])) order.push(r[x]);
      if (config.sort !== "y") order = taxonomyOrder(order, barTaxa);
      if (config.sort === "y") {
        // A percent stack is all 100% wide, so "by value" means by the
        // category's total — otherwise the ordering says nothing. The
        // same is true of a group of bars, whose height says nothing
        // about the category until the group is added up.
        const totals = new Map();
        for (const r of rows) {
          totals.set(r[x], (totals.get(r[x]) || 0) + (+r[y] || 0));
        }
        order.sort((a, b) => (totals.get(b) || 0) - (totals.get(a) || 0));
      }
      // Which names end up on which axis. Grouped, the bands are the
      // series and the facets are the category; stacked, the bands are
      // the category and there are no facets. Every margin below is room
      // for a name, so each has to be measured against the names that
      // will actually be there -- sized for the category either way, the
      // left of a grouped horizontal chart reserved seven characters for
      // "Boone" and cut "Emergencies" down to "nergencies".
      const bandValues = grouped ? domain : order;
      const room = (values) =>
        Math.min(220, 16 + 6.6 * Math.max(...values.map((v) => String(v ?? "").length)));
      if (horizontal) {
        if (grouped) {
          fyDomain = order;
          // In the colour order, so a series sits in the same place in
          // every facet.
          yDomain = domain;
          // The facet names sit on the right, and nothing had reserved
          // them any width: "Jackson" arrived as "Jacksc".
          marginRight = room(order);
        } else {
          yDomain = order;
        }
        marginLeft = room(bandValues);
        // A band tall enough to read -- and a group needs one per bar,
        // not one per category.
        const bands = order.length * (grouped ? domain.length : 1);
        height = Math.max(320, Math.min(1600, bands * 22 + 90));
      } else {
        if (grouped) {
          fxDomain = order;
          // The label somebody wrote for the category goes with the
          // category onto the facet axis.
          //
          // No axis under the bars. It named the series under every
          // bar of every group -- "Local articles", "Newsrooms
          // publishing", seven times over, slanted to fit -- and the
          // key above the chart already says which colour is which.
          xScale = { domain, axis: null };
        } else {
          xScale.domain = order;
        }
        // Upright labels would collide; rotate and reserve the depth.
        // A group draws no labels under its bars, so it has none to
        // rotate.
        const ticks = grouped ? 0 : bandValues.length;
        if (ticks > 8) {
          xScale.tickRotate = -45;
          marginBottom = Math.min(160, 40 + 5.2 * (room(bandValues) - 16) / 6.6);
        }
      }
    }

    // OUR LEGEND, NOT PLOT'S. Plot's swatches sat flush against their
    // labels and wrapped wherever a label ended, so ten needs read as a
    // jumble. Ours is a grid: every swatch in the same column position, a
    // gap before each label, labels in the text colour. Plot is told not to
    // draw one.
    const keyed = color && color.legend && color.domain && color.domain.length > 1;
    const plot = Plot.plot({
      width,
      height,
      // Room above a standing bar for the share written over it.
      ...(shares && !horizontal ? { marginTop: 30 } : {}),
      marginLeft,
      marginRight,
      marginBottom,
      style: { background: "transparent", color: t.ink,
               fontFamily: FONT },
      color: color ? { ...color, legend: false } : color,
      // The value axis carries the percent formatting: x when the bars
      // run horizontally, y when they stand up.
      //
      // Under sideways bars read as shares, the axis is named beneath its
      // middle. Plot put the name at the right-hand end, under the last
      // tick, where "Share of local stories" read as a note on "40".
      x: { ...xScale, ...(percentAxis && horizontal ? { percent: true } : {}),
           ...(shares && horizontal ? { labelAnchor: "center" } : {}),
           ...(valueDomain && horizontal ? { domain: valueDomain } : {}) },
      // Laid sideways, the vertical axis is the categories, and they name
      // themselves: left to Plot it was titled with the column's own name,
      // "CIN (primary)" up the side of a list of the ten needs. A label
      // somebody wrote still shows.
      y: { label: config.ylabel || (horizontal ? null : undefined),
           tickSize: 0, grid: false,
           ...(percentAxis && !horizontal ? { percent: true } : {}),
           ...(yDomain ? { domain: yDomain } : {}),
           ...(valueDomain && !horizontal ? { domain: valueDomain } : {}) },
      // The facet axes, which only a group of bars uses. Without a domain
      // here the ordering computed above reached nothing, and the label
      // somebody wrote for the category stayed on an axis now showing the
      // series.
      //
      // Under the groups, where a bar chart's categories are read, and
      // with no label unless somebody wrote one. Along the top the
      // column's own name was drawn through the middle category:
      // "Day" on top of "Wednesday".
      ...(fxDomain
        ? { fx: { domain: fxDomain, axis: "bottom",
                  label: config.xlabel || null, tickSize: 0 } }
        : {}),
      ...(fyDomain
        ? { fy: { domain: fyDomain, label: config.xlabel || undefined,
                  tickSize: 0 } }
        : {}),
      marks,
    });
    el.appendChild(plot);
    // The key reads as the bars do. Side by side, or laid sideways, the
    // order runs the same way as the key.
    if (keyed) {
      // A standing stack's key reads down its columns from the bottom
      // segment up: the first series sits at the bottom of every bar, so
      // it heads the first column, and the stack is read column by column.
      const standing = kind === "bar" && !horizontal && series && config.stacked !== false;
      const key = swatchLegend(color.domain, color.range);
      if (standing) key.className += " dd-key-by-column";
      el.prepend(key);
    }
  }

  // A key of colour swatches: one per category, in the chart's own order.
  // One swatch and its label, as every legend draws them: a coloured
  // span and text. The class names differ by legend (the bar chart's key
  // and the d3 charts' legend are styled apart), so they are passed in.
  function swatchItem(label, colour, classes) {
    const c = classes || {};
    const item = document.createElement("span");
    if (c.item) item.className = c.item;
    const swatch = document.createElement("span");
    swatch.className = c.swatch || "dd-swatch";
    if (colour) swatch.style.background = colour;
    if (c.label) {
      const text = document.createElement("span");
      text.className = c.label;
      text.textContent = String(label);
      item.append(swatch, text);
    } else {
      item.append(swatch, String(label));
    }
    return { item, swatch };
  }

  // A legend of [label, colour] pairs. Three builders drew this three
  // ways; the bar chart's key and the d3 charts' legend now differ only
  // in their class names.
  function legend(entries, classes) {
    const div = document.createElement("div");
    div.className = (classes && classes.root) || "dd-legend";
    for (const [label, colour] of entries) {
      div.appendChild(swatchItem(label, colour, classes).item);
    }
    return div;
  }

  function swatchLegend(domain, range) {
    return legend(domain.map((name, i) => [name, range[i % range.length]]), {
      root: "dd-legend dd-key", item: "dd-key-item",
      swatch: "dd-key-swatch", label: "dd-key-label",
    });
  }

  // --- taking the data somewhere else --------------------------------------
  //
  // The table view is where somebody looks at the numbers, so it is where
  // they will want them out. Two formats, because the two tools take data
  // two different ways: Flourish uploads a file, Datawrapper pastes into a
  // box, and its box reads tab-separated the way a spreadsheet copies.

  // A field named "__..." is about the rows, not a column of them -- a
  // group's unique bylines, which the table puts in the group's name. It is
  // neither drawn as a column nor exported.
  const columnsOf = (row) => Object.keys(row || {}).filter((k) => !k.startsWith("__"));

  function asDelimited(rows, sep) {
    const cols = columnsOf(rows[0]);
    const cell = (v) => {
      const s = v === null || v === undefined ? "" : String(v);
      // A comma or a quote or a newline inside a value breaks the row it
      // sits in unless it is quoted, and a quote inside a quoted value has
      // to be doubled. Datawrapper and Flourish both read it this way.
      return /["\n\r]|,|\t/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    };
    return [cols.join(sep)]
      .concat(rows.map((r) => cols.map((c) => cell(r[c])).join(sep)))
      .join("\n");
  }

  function download(text, name, type) {
    const url = URL.createObjectURL(new Blob([text], { type: type }));
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    link.click();
    // Revoked on the next turn: revoking synchronously races the click in
    // some browsers and the file arrives empty.
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function exportBar(el, rows, slug, withCsv) {
    const bar = document.createElement("div");
    bar.className = "dd-export";

    let csv = null;
    if (withCsv) {
      csv = document.createElement("button");
      csv.type = "button";
      csv.textContent = "Download CSV";
      csv.title = "Flourish takes a CSV upload";
      csv.addEventListener("click", () =>
        download(asDelimited(rows, ","), (slug || "data") + ".csv", "text/csv"));
    }

    const copy = document.createElement("button");
    copy.type = "button";
    copy.textContent = "Copy for Datawrapper";
    copy.title = "Tab-separated, which is what its paste box reads";
    copy.addEventListener("click", () => {
      const text = asDelimited(rows, "\t");
      const said = (ok) => {
        copy.textContent = ok ? "Copied" : "Press \u2318C";
        setTimeout(() => { copy.textContent = "Copy for Datawrapper"; }, 2000);
      };
      // Clipboard access needs a secure context and a permission that can
      // be refused. A textarea the reader can copy from by hand is the
      // fallback, rather than a button that silently does nothing.
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(() => said(true), () => said(false));
      } else {
        const box = document.createElement("textarea");
        box.className = "dd-copybox";
        box.value = text;
        bar.appendChild(box);
        box.select();
        said(false);
      }
    });

    const note = document.createElement("span");
    note.className = "dd-export-note";
    // What the buttons take, which is every row of the data. A grouped
    // table draws fewer -- one per byline, not one per byline and newsroom
    // -- so "1,983 rows" beside "Showing 500 of 1,728" read as a
    // contradiction until each number said what it counted.
    note.textContent = rows.length.toLocaleString() + " rows to export";

    if (csv) bar.append(csv);
    bar.append(copy, note);
    el.appendChild(bar);
  }

  // A feed is not always a list of rows. The map kinds carry
  // {meta, areas, points} -- named lists plus a metadata object -- which
  // the chart path has always understood and this one had not:
  // `Object.keys(rows[0])` read `undefined` and threw, so "View data" was
  // dead on every map ever published, with the failure only in the console.
  function tablesIn(data) {
    if (Array.isArray(data)) return data.length ? [{ name: "", rows: data }] : [];
    if (!data || typeof data !== "object") return [];
    // A figure is a drawing, not data (visuals.views.tables_in says why).
    if (data.figure || data.swipe) return [];
    return Object.entries(data)
      .filter(([, v]) => Array.isArray(v) && v.length)
      .map(([name, rows]) => ({ name, rows }));
  }

  // A blank sorts last whichever way the column runs: a newsroom with no
  // owner recorded is not the smallest owner, and sorting descending should
  // not bring every gap to the top.
  function compareCells(x, y, num, dir) {
    const bx = x == null || x === "", by = y == null || y === "";
    if (bx || by) return bx === by ? 0 : bx ? 1 : -1;
    const c = num
      ? +x - +y
      // A link sorts by its text: `[Weston ...](...)` is filed under W.
      : String(cellText(x)).localeCompare(String(cellText(y)), undefined, { numeric: true });
    return c * dir;
  }

  // Which group a row is in at depth `d`: the values of every outer Row down
  // to and including that one. Two owners can each have a newsroom called
  // "News", so a group is its whole path, never its last name alone.
  function groupPath(row, outer, d) {
    return JSON.stringify(outer.slice(0, d + 1).map((c) => row[c] ?? ""));
  }

  // SORTING KEEPS A GROUP TOGETHER. Flat, it is an ordinary sort. Grouped,
  // each group is placed by its BEST member under the column and direction
  // chosen -- the largest when descending, the smallest when ascending --
  // and its members sort inside it. Not by a total: unique bylines do not
  // add up, since a reporter filing for two of an owner's papers is one at
  // each and one person overall. The best member never double-counts.
  //
  // Sorting by a Row column works the same way, and needs no special case:
  // every member of a group shares its outer Rows, so its best is its name.
  function orderRows(rows, col, num, dir, outer) {
    const leaf = (a, b) => compareCells(a[col], b[col], num, dir);
    if (!outer.length) return rows.slice().sort(leaf);
    const best = outer.map(() => new Map());
    outer.forEach((_, d) => {
      for (const r of rows) {
        const key = groupPath(r, outer, d);
        const v = r[col];
        if (!best[d].has(key) || compareCells(v, best[d].get(key), num, dir) < 0) {
          best[d].set(key, v);
        }
      }
    });
    return rows.slice().sort((a, b) => {
      for (let d = 0; d < outer.length; d++) {
        const ka = groupPath(a, outer, d), kb = groupPath(b, outer, d);
        if (ka === kb) continue;
        // Two groups tied on their best still may not interleave.
        return compareCells(best[d].get(ka), best[d].get(kb), num, dir)
          || ka.localeCompare(kb);
      }
      return leaf(a, b);
    });
  }

  // Sorted rows into one entry per outermost group, in the order they
  // arrive. Each line records the shallowest inner group it opens (1 and
  // deeper), or -1 when it opens none, which is what decides whether an
  // inner group's name is said on that line.
  function stackRows(sorted, outer) {
    const groups = [];
    let current = null;
    sorted.forEach((row, i) => {
      const key = groupPath(row, outer, 0);
      if (!current || current.key !== key) {
        current = { key, name: row[outer[0]], lines: [] };
        groups.push(current);
      }
      let opens = -1;
      for (let d = 1; d < outer.length; d++) {
        const prev = current.lines.length ? sorted[i - 1] : null;
        if (!prev || groupPath(row, outer, d) !== groupPath(prev, outer, d)) {
          opens = d;
          break;
        }
      }
      current.lines.push({ row, opens });
    });
    return groups;
  }

  // SORT AND FILTER ON EVERY TABLE, and nesting when it is asked for.
  //
  // `config.rows` names the columns that are Rows, in order, resolved on the
  // server from the pivot's dimensions; the feed cannot say where Rows end
  // and Values begin, and guessing from the values fails on a year. With
  // "Group rows" ticked, every Row but the last is a group, and the first
  // Row is one displayed row each -- see stackRows.
  //: Rows a table draws at once unless its config says otherwise
  //: (`page_rows`). The rest are a page away, not gone.
  const PAGE_DEFAULT = 100;

  // A LINK IN A CELL is written the way Datawrapper and every Markdown
  // reader write one: `[headline](https://...)`. An uploaded list of
  // stories otherwise had to carry its URLs as a column of their own --
  // a column of addresses nobody reads, beside a headline nobody can
  // click. Only http and https: a cell is data from a file, and a
  // `javascript:` link in it would run in the reader's page.
  const CELL_LINK = /^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/;

  function cellLink(value) {
    const m = typeof value === "string" ? CELL_LINK.exec(value.trim()) : null;
    return m ? { text: m[1], href: m[2] } : null;
  }

  // What a reader sees in a cell, which is what they filter and sort on:
  // a link's text, not the Markdown around it or the address inside it.
  function cellText(value) {
    const link = cellLink(value);
    return link ? link.text : (value ?? "");
  }

  function fillCell(node, value) {
    const link = cellLink(value);
    if (!link) {
      node.textContent = value ?? "";
      return;
    }
    const a = document.createElement("a");
    a.href = link.href;
    a.textContent = link.text;
    a.target = "_blank";
    a.rel = "noopener";
    node.replaceChildren(a);
  }

  //: A text column whose values average more than this many characters
  //: is prose -- a paragraph, a quotation -- and is given the width to be
  //: read at, rather than squeezed to whatever the short columns left.
  const PROSE_CHARS = 80;

  function proseColumns(rows, cols, numeric) {
    return new Set(cols.filter((c) => {
      if (numeric.has(c)) return false;
      const lengths = rows.map((r) => String(cellText(r?.[c])).length).filter((n) => n);
      return lengths.length > 0 &&
        lengths.reduce((a, b) => a + b, 0) / lengths.length > PROSE_CHARS;
    }));
  }

  // AMERICAN DATES. A column of ISO dates is shown MM-DD-YYYY and still
  // sorts on the ISO value underneath, which orders by itself where
  // MM-DD-YYYY would file every January first.
  const ISO_DAY = /^(\d{4})-(\d{2})-(\d{2})$/;
  function usDate(value) {
    const m = ISO_DAY.exec(String(value ?? ""));
    return m ? `${m[2]}-${m[3]}-${m[1]}` : value;
  }
  function dateColumns(rows, cols) {
    return new Set(cols.filter((c) => {
      const vals = rows.map((r) => r?.[c]).filter((v) => v != null && v !== "");
      return vals.length > 0 && vals.every((v) => ISO_DAY.test(String(v)));
    }));
  }

  // A LIST IN A CELL is names separated by semicolons -- the outlets a story
  // names. Long ones show their first few and "+N more"; the filter always
  // searches the whole list, and a match behind the limit opens the cell,
  // or a row would stay in the table with no visible reason why.
  function listItems(value) {
    return String(value ?? "").split(/;\s*/).map((s) => s.trim()).filter(Boolean);
  }
  // A link is one value, whatever its text says. "...to close later this
  // year; printing moves to Iowa" made the whole Headline column a list,
  // and a list cell is text, so 112 headlines drew as raw Markdown.
  function listColumns(rows, cols, numeric) {
    return new Set(cols.filter((c) => !numeric.has(c) &&
      rows.some((r) => !cellLink(r?.[c]) && listItems(r?.[c]).length > 1)));
  }
  const csvOf = (s) => String(s || "").split(",").map((x) => x.trim()).filter(Boolean);

  function oneTable(rows, config) {
    // The first row that is actually an object. A list of bare numbers or
    // strings has no columns to name, and keying off row zero regardless
    // gave `0, 1, 2` as headers.
    const first = rows.find((r) => r && typeof r === "object" && !Array.isArray(r));
    const table = document.createElement("table");
    table.className = "dd-table";
    const tbody = document.createElement("tbody");
    if (!first) {
      for (const row of rows.slice(0, 500)) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.textContent = row ?? "";
        if (isFiniteNumber(row)) td.className = "num";
        tr.appendChild(td);
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      return table;
    }

    // THE LAYOUT an author chose on the Look step: columns shown as a
    // detail line under each row, one shown as chips above the table,
    // columns hidden. With none of it the table is every column, as ever.
    const every = columnsOf(first);
    const detail = csvOf(config && config.detail_columns).filter((c) => every.includes(c));
    const chipCol = config && every.includes(config.filter_column) ? config.filter_column : "";
    const hidden = new Set(csvOf(config && config.hidden_columns));
    const cols = every.filter((c) => !hidden.has(c) && !detail.includes(c) && c !== chipCol);
    const limit = parseInt((config && config.list_limit) || "0", 10) || 0;
    const asked = parseInt((config && config.page_rows) || "0", 10);
    const PAGE = asked > 0 ? asked : PAGE_DEFAULT;
    // A column is a number when every value in it is, so one "n/a" in a
    // column of counts sorts it as text rather than sorting it wrongly.
    const numeric = new Set(cols.filter((c) => rows.some(
      (r) => r?.[c] != null && r[c] !== "") && rows.every(
      (r) => r?.[c] == null || r[c] === "" || isFiniteNumber(r[c]))));
    const named = ((config && config.rows) || []).filter((c) => cols.includes(c));
    const outer = config && config.group_rows ? named.slice(0, -1) : [];
    const prose = proseColumns(rows, cols, numeric);
    const dates = dateColumns(rows, every);
    const lists = limit ? listColumns(rows, [...cols, ...detail], numeric) : new Set();
    const opened = new Set();   // "row index|column" a reader expanded
    let chip = "";
    // What a reader sees in a cell -- and so what the filter searches.
    const shownText = (c, v) => {
      const t = String(cellText(v));
      return dates.has(c) ? `${usDate(v)} ${t}` : t;
    };
    const allGroups = outer.length
      ? new Set(rows.map((r) => groupPath(r, outer, 0))).size
      : rows.length;

    // Flat opens in the feed's own order, which is the pivot's. Grouped
    // cannot: the feed is largest-first across every group, which would
    // scatter an owner's newsrooms down the page. It opens on the first
    // Value, largest first, which is the same question asked group by group.
    const firstValue = cols.findIndex((c) => !named.includes(c) && numeric.has(c));
    let sortAt = outer.length ? (firstValue >= 0 ? firstValue : 0) : -1;
    let dir = sortAt >= 0 && numeric.has(cols[sortAt]) ? -1 : 1;

    const wrap = document.createElement("div");
    wrap.className = "dd-tableview";
    const bar = document.createElement("div");
    bar.className = "dd-table-bar";
    const search = document.createElement("input");
    search.type = "search";
    search.placeholder = "Filter rows\u2026";
    search.setAttribute("aria-label", "Filter the rows");
    const count = document.createElement("span");
    count.className = "dd-table-count";
    const chips = document.createElement("div");
    chips.className = "dd-chips";
    chips.setAttribute("role", "group");
    if (chipCol) {
      chips.setAttribute("aria-label", chipCol);
      const values = [...new Set(rows.map((r) => r?.[chipCol]).filter((v) => v != null && v !== ""))];
      for (const v of ["", ...values]) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "dd-chip";
        b.textContent = v === "" ? "All" : String(v);
        b.addEventListener("click", () => { chip = v; page = 0; paint(); });
        b.dataset.value = v;
        chips.appendChild(b);
      }
    }
    bar.append(search, ...(chipCol ? [chips] : []), count);
    const scroll = document.createElement("div");
    scroll.className = "dd-table-scroll";
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    thead.appendChild(headRow);
    // FIXED WIDTHS ACROSS PAGES. Laid out automatically, a column was as
    // wide as the longest value on the page in view, so turning a page of
    // the Newsrooms by county table moved every column as the county names
    // got longer or shorter. With more than one page, each column's share
    // of the width is fixed from its header and its longest value in every
    // row, not the page's; the table is never narrower than those widths,
    // so a wide one still scrolls.
    const colgroup = document.createElement("colgroup");
    if (rows.length > PAGE && cols.length) {
      const widest = cols.map((c) => Math.min(
        prose.has(c) ? 60 : 40,
        Math.max(String(c).length + 3, ...rows.map((r) => shownText(c, r?.[c]).length + 2)),
      ));
      const total = widest.reduce((a, b) => a + b, 0);
      for (const w of widest) {
        const col = document.createElement("col");
        col.style.width = `${((w / total) * 100).toFixed(2)}%`;
        colgroup.appendChild(col);
      }
      table.style.tableLayout = "fixed";
      table.style.minWidth = `${total}ch`;
    }
    table.append(colgroup, thead, tbody);
    scroll.appendChild(table);
    // PAGES, NOT A CAP. The table drew its first 500 rows and stopped, and
    // nothing on the page said the rest could not be reached: a byline
    // table of 1,728 showed 500 with no way to the other 1,228 but the
    // filter. A hundred a page, with the way forward under the rows where
    // somebody arrives after reading them.
    let page = 0;
    const pager = document.createElement("div");
    pager.className = "dd-pager";
    const prev = document.createElement("button");
    prev.type = "button";
    prev.textContent = "\u2039 Previous";
    const where = document.createElement("span");
    where.className = "dd-pager-at";
    const next = document.createElement("button");
    next.type = "button";
    next.textContent = "Next \u203A";
    pager.append(prev, where, next);
    prev.addEventListener("click", () => { page -= 1; paint(); });
    next.addEventListener("click", () => { page += 1; paint(); });
    wrap.append(bar, scroll, pager);

    // One page of `items`, with the pager set for it. Sorting and
    // filtering go back to the first page: the tenth page of a different
    // order is not a place anybody meant to be.
    function onePage(items) {
      const pages = Math.max(1, Math.ceil(items.length / PAGE));
      page = Math.min(Math.max(page, 0), pages - 1);
      const from = page * PAGE;
      const slice = items.slice(from, from + PAGE);
      pager.hidden = pages === 1;
      if (pager.onPages) pager.onPages();
      prev.disabled = page === 0;
      next.disabled = page === pages - 1;
      where.textContent = `${(from + 1).toLocaleString()}\u2013${(from + slice.length).toLocaleString()} of ${items.length.toLocaleString()}`;
      return slice;
    }

    // One cell: a date shown American, a list cut to its limit, otherwise
    // text or a link.
    function drawCell(node, c, value, key, needle) {
      if (dates.has(c)) { node.textContent = usDate(value) ?? ""; return; }
      if (!lists.has(c)) { fillCell(node, value); return; }
      const items = listItems(value);
      const id = `${key}|${c}`;
      const behind = items.slice(limit);
      const hit = needle && behind.some((i) => i.toLowerCase().includes(needle));
      const all = items.length <= limit || opened.has(id) || hit;
      node.replaceChildren();
      const wrapItems = document.createElement("span");
      wrapItems.className = "dd-items";
      for (const item of all ? items : items.slice(0, limit)) {
        const span = document.createElement("span");
        span.className = "dd-item";
        span.textContent = item;
        wrapItems.appendChild(span);
      }
      node.appendChild(wrapItems);
      if (items.length <= limit) return;
      if (!all || opened.has(id)) {
        const more = document.createElement("button");
        more.type = "button";
        more.className = "dd-more";
        more.textContent = all ? "show less" : `+${behind.length} more`;
        more.addEventListener("click", () => {
          if (opened.has(id)) opened.delete(id); else opened.add(id);
          paint();
        });
        node.appendChild(more);
      }
    }

    function paint() {
      const needle = search.value.trim().toLowerCase();
      const searched = [...cols, ...detail, ...(chipCol ? [chipCol] : [])];
      const found = rows.filter((r) =>
        (!chip || String(r?.[chipCol]) === String(chip)) &&
        (!needle || searched.some(
          (c) => shownText(c, r?.[c]).toLowerCase().includes(needle))));
      for (const b of chips.children) {
        b.setAttribute("aria-pressed", String(b.dataset.value === String(chip)));
      }
      const list = sortAt < 0
        ? found
        : orderRows(found, cols[sortAt], numeric.has(cols[sortAt]), dir, outer);

      headRow.replaceChildren();
      cols.forEach((c, k) => {
        const th = document.createElement("th");
        if (numeric.has(c)) th.className = "num";
        if (prose.has(c)) th.className = "prose";
        const b = document.createElement("button");
        b.type = "button";
        b.textContent = c + (k === sortAt ? (dir === 1 ? " \u25B2" : " \u25BC") : "");
        b.addEventListener("click", () => {
          if (k === sortAt) dir = -dir;
          else { sortAt = k; dir = numeric.has(c) ? -1 : 1; }
          page = 0;
          paint();
        });
        if (k === sortAt) th.setAttribute("aria-sort", dir === 1 ? "ascending" : "descending");
        th.appendChild(b);
        headRow.appendChild(th);
      });

      tbody.replaceChildren();
      table.querySelectorAll("tbody.dd-record").forEach((t) => t.remove());
      if (!outer.length) {
        const shown = onePage(list);
        for (const row of shown) {
          const key = rows.indexOf(row);
          // A record with a detail line is its own <tbody>: its two lines
          // hover, page and read as one.
          const body = detail.length ? document.createElement("tbody") : tbody;
          if (detail.length) body.className = "dd-record";
          const tr = document.createElement("tr");
          for (const c of cols) {
            const value = row?.[c];
            const td = document.createElement("td");
            drawCell(td, c, value, key, needle);
            if (numeric.has(c)) td.className = "num";
            if (prose.has(c) && !detail.length) td.className = "prose";
            if (dates.has(c)) td.className = "dd-date";
            if (detail.length && cellLink(value)) td.classList.add("dd-lead");
            tr.appendChild(td);
          }
          body.appendChild(tr);
          for (const c of detail) {
            const value = row?.[c];
            if (value == null || value === "") continue;
            const line = document.createElement("tr");
            line.className = "dd-detail";
            const td = document.createElement("td");
            td.colSpan = cols.length;
            td.dataset.label = c;
            const block = document.createElement("div");
            block.className = "dd-detail-text";
            drawCell(block, c, value, key, needle);
            td.appendChild(block);
            line.appendChild(td);
            body.appendChild(line);
          }
          if (detail.length) table.appendChild(body);
        }
        count.textContent = needle || chip
          ? `${list.length.toLocaleString()} of ${rows.length.toLocaleString()}`
          : "";
        return;
      }

      // ONE DISPLAYED ROW PER GROUP. A byline filing for seven papers is one
      // row with seven lines in it, not seven rows: the reader is counting
      // bylines, and a byline spread down the page over rows that each look
      // like a record reads as seven of them. Every column below the first
      // Row is a stack of lines, one per leaf, aligned across the columns so
      // a line reads across as one record.
      const groups = stackRows(list, outer);
      const shown = onePage(groups);
      for (const group of shown) {
        const tr = document.createElement("tr");
        tr.className = "dd-grouped";
        for (const c of cols) {
          const td = document.createElement("td");
          if (c === outer[0]) {
            fillCell(td, group.name);
            // The group's own unique bylines, counted across its rows by the
            // server: "Gray Television (42)". The rows cannot be summed for
            // it -- one reporter at three stations is one byline.
            const total = group.lines[0]?.row?.__group_bylines?.[c];
            if (total != null) {
              const n = document.createElement("span");
              n.className = "dd-group-total";
              n.textContent = ` (${Number(total).toLocaleString()})`;
              n.title = `${Number(total).toLocaleString()} unique bylines across its rows`;
              td.appendChild(n);
            }
            tr.appendChild(td);
            continue;
          }
          if (numeric.has(c)) td.className = "num";
          const depth = outer.indexOf(c);
          const stack = document.createElement("div");
          stack.className = "dd-stack";
          for (const line of group.lines) {
            const div = document.createElement("div");
            div.className = "dd-line";
            drawCell(div, c, line.row?.[c], rows.indexOf(line.row), needle);
            // An inner group is named on its first line and left unsaid on
            // the lines after it, as the outermost one is by the row itself.
            if (depth > 0 && (line.opens < 0 || depth < line.opens)) {
              div.classList.add("dd-said");
            }
            stack.appendChild(div);
          }
          td.appendChild(stack);
          tr.appendChild(td);
        }
        tbody.appendChild(tr);
      }
      // Named by the column it counts, and not pluralised by machine:
      // "Publisher names" is how that went last time.
      const unit = `, one row per ${outer[0]}`;
      count.textContent = needle
        ? `${groups.length.toLocaleString()} of ${allGroups.toLocaleString()}${unit}`
        : `${groups.length.toLocaleString()}${unit}`;
    }

    search.addEventListener("input", () => { page = 0; paint(); });
    paint();
    return wrap;
  }

  // Who to credit and who to ask, shown with the numbers rather than on
  // the page around them. A reader who opens the data is the one checking
  // the chart, and this is the answer to "says who?" -- it also travels
  // into the embed, where there is no page of ours to put it on.
  function creditLine(el, credits) {
    if (!credits || !credits.length) return;
    const p = document.createElement("p");
    p.className = "dd-credit";
    credits.forEach((c, i) => {
      if (i) p.appendChild(document.createTextNode(" · "));
      p.appendChild(document.createTextNode(`${c.dataset}: `));
      if (c.contact) {
        const a = document.createElement("a");
        a.href = `mailto:${c.contact}`;
        a.textContent = c.owner || c.contact;
        p.appendChild(a);
      } else {
        p.appendChild(document.createTextNode(c.owner || ""));
      }
    });
    el.appendChild(p);
  }

  // `takeaway` is whatever the page wants at the top of this panel --
  // the download links, and which version they ask for. It belongs here
  // rather than under the chart: it is about the data, and the panel is
  // where somebody has gone looking for the data. Under the chart it was
  // a footer on a figure that already carries its own title and source
  // inside its bounds.
  // `takeaway` is whatever the page wants at the top of this panel --
  // the download links, and which version they ask for. `back` is the
  // control that returns to the chart, which belongs here rather than on
  // the figure it has replaced: a caption under a table is not where
  // somebody looks for the way out of it.
  //
  // Both are moved rather than built, because the page made them and
  // knows what they say. Moving is also what keeps them out of
  // `replaceChildren`'s way when the chart draws again.
  // A REPORT IS NOT A LIST OF ROWS.
  //
  // The byline report is one row per byline with several publications under
  // it, and those publications belong to owners: six Rust Communications
  // titles under one byline are ONE owner, not six. Flattened into a plain
  // table it is six rows repeating the byline; rendered as two lists it says
  // which publications and which owners and never which owner ran which
  // publication.
  //
  // So the query returns long form -- subject, item, group, value -- and this
  // nests it twice: items group under their owner, groups stack under the
  // subject, and both cells emit the same groups in the same order so a group
  // reads across.
  function renderRoster(el, config, rows, opts, t) {
    const subject = config.subject, item = config.item;
    const group = config.item_group, value = config.item_value;
    // THE BOX SAYS THE EXCEPTION. The builder stores a checkbox only when it
    // is ticked -- unticked writes nothing at all -- so a flag meaning "on"
    // can never be turned off: unticking it is indistinguishable from never
    // having seen it. Both of these name the non-default instead. Unticked,
    // the roster totals and offers search, as every roster did before either
    // setting existed.
    const totals = config.roster_no_total !== true;
    const searchable = config.roster_no_search !== true;
    if (!subject || !item) {
      el.textContent = "Pick the column to make one row per, and the column that repeats under it.";
      return;
    }

    // Long form in, nested out. Insertion order is the query's order, which
    // is the author's: a roster sorted by articles arrives that way.
    const bySubject = new Map();
    for (const row of rows) {
      const key = String(row[subject] ?? "");
      if (!key) continue;
      if (!bySubject.has(key)) bySubject.set(key, []);
      bySubject.get(key).push({
        item: String(row[item] ?? ""),
        group: group ? String(row[group] ?? "") : "",
        value: value ? Number(row[value]) || 0 : null,
      });
    }
    const subjects = [...bySubject].map(([name, items]) => ({
      name,
      items,
      total: items.reduce((sum, i) => sum + (i.value || 0), 0),
      groups: new Set(items.map((i) => i.group)).size,
    }));

    const draw = config.roster_draw === "0"
      ? Infinity
      : Math.max(1, parseInt(config.roster_draw, 10) || 400);

    // NO COUNT COLUMNS. A first version carried "how many items" and "how
    // many groups" beside the total, and on a byline report both read 1 and 1
    // on almost every row -- most reporters file at one newsroom. Two columns
    // of ones, and their labels came out pluralised by machine ("Publisher
    // names"). The chips themselves say how many there are, and the eye counts
    // three lines faster than it reads the number 3.
    const cols = [
      { label: labelOf(subject), sort: (s) => s.name },
      // ONLY WHEN THE NUMBER ADDS UP. Articles do: forty here and ten there
      // is fifty. Unique bylines do not -- a reporter filing for two papers
      // is one at each and one person overall, so summing per-publication
      // counts under an owner double-counts exactly the people the report
      // is about. The author says which kind of number this is.
      value && totals ? { label: "Total", num: true, sort: (s) => s.total } : null,
      { label: labelOf(item), pair: "item", sort: (s) => s.items.length },
      group ? { label: labelOf(group), pair: "group", sort: (s) => s.groups } : null,
    ].filter(Boolean);

    // With no total the first column is the subject, and a subject sorts
    // alphabetically rather than largest-first.
    let sortAt = value && totals ? 1 : 0;
    let dir = value && totals ? -1 : 1;

    const wrap = document.createElement("div");
    wrap.className = "dd-roster";
    const bar = document.createElement("div");
    bar.className = "dd-roster-bar";
    const search = document.createElement("input");
    search.type = "search";
    search.placeholder = `Search ${labelOf(subject).toLowerCase()}, ${labelOf(item).toLowerCase()}…`;
    search.setAttribute("aria-label", "Search the roster");
    const pick = document.createElement("select");
    pick.setAttribute("aria-label", labelOf(group || item));
    const count = document.createElement("p");
    count.className = "dd-roster-count";
    const scroll = document.createElement("div");
    scroll.className = "dd-roster-scroll";
    const table = document.createElement("table");
    table.className = "dd-roster-table";
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    const tbody = document.createElement("tbody");
    thead.append(headRow);
    table.append(thead, tbody);
    scroll.append(table);

    // THE DROPDOWN IS THE DATA. Its options are the distinct groups the query
    // returned, so the SQL informs it by what it selects and there is no
    // second configuration to fall out of step.
    if (group) {
      const seen = [...new Set(rows.map((r) => String(r[group] ?? "")).filter(Boolean))].sort();
      pick.append(new Option(`Any ${labelOf(group).toLowerCase()}`, ""));
      for (const name of seen) pick.append(new Option(name, name));
      bar.append(pick);
    }
    if (searchable) bar.insertBefore(search, bar.firstChild);
    if (bar.childElementCount) wrap.append(bar);
    wrap.append(count, scroll);
    el.replaceChildren(wrap);

    function matching() {
      const needle = search.value.trim().toLowerCase();
      const only = group ? pick.value : "";
      return subjects.filter((s) => {
        if (only && !s.items.some((i) => i.group === only)) return false;
        if (!needle) return true;
        return (s.name + " " + s.items.map((i) => i.item + " " + i.group).join(" "))
          .toLowerCase().includes(needle);
      });
    }

    function grouped(items) {
      const order = [];
      const by = new Map();
      for (const i of items) {
        if (!by.has(i.group)) { by.set(i.group, []); order.push(i.group); }
        by.get(i.group).push(i);
      }
      return order.map((name) => ({ name, items: by.get(name) }));
    }

    function chipsFor(subjectRow, which) {
      const box = document.createElement("div");
      box.className = "dd-roster-chips";
      for (const block of grouped(subjectRow.items)) {
        const cell = document.createElement("div");
        cell.className = "dd-roster-grp";
        // Both columns reserve the block's height, so the group name sits
        // level with the first item it owns rather than drifting.
        cell.style.setProperty("--n", block.items.length);
        if (which === "group") {
          cell.append(chip(block.name));
        } else {
          for (const i of block.items) {
            const c = chip(i.item);
            if (i.value !== null) {
              const n = document.createElement("span");
              n.className = "dd-roster-n";
              n.textContent = " " + i.value.toLocaleString();
              c.append(n);
            }
            c.title = block.name ? `${i.item} — ${block.name}` : i.item;
            cell.append(c);
          }
        }
        box.append(cell);
      }
      return box;
    }

    function chip(text) {
      const span = document.createElement("span");
      span.className = "dd-roster-chip";
      span.textContent = text;
      return span;
    }

    function paint() {
      const found = matching();
      const order = found.slice().sort((a, b) => {
        const col = cols[sortAt];
        const x = col.sort ? col.sort(a) : a.name;
        const y = col.sort ? col.sort(b) : b.name;
        const c = typeof x === "number" ? x - y : String(x).localeCompare(String(y));
        return c * dir;
      });

      headRow.replaceChildren();
      cols.forEach((col, k) => {
        const th = document.createElement("th");
        if (col.num) th.className = "num";
        if (col.sort) {
          const b = document.createElement("button");
          b.type = "button";
          b.textContent = col.label + (k === sortAt ? (dir === 1 ? " ▲" : " ▼") : "");
          b.addEventListener("click", () => {
            if (k === sortAt) dir = -dir;
            else { sortAt = k; dir = col.num ? -1 : 1; }
            paint();
          });
          th.append(b);
          if (k === sortAt) th.setAttribute("aria-sort", dir === 1 ? "ascending" : "descending");
        } else th.textContent = col.label;
        headRow.append(th);
      });

      tbody.replaceChildren();
      for (const s of order.slice(0, draw)) {
        const tr = document.createElement("tr");
        for (const col of cols) {
          const td = document.createElement("td");
          if (col.pair) td.append(chipsFor(s, col.pair));
          else if (col.num) {
            td.className = "num";
            td.textContent = col.sort(s).toLocaleString();
          } else td.textContent = s.name;
          tr.append(td);
        }
        tbody.append(tr);
      }
      const shown = Math.min(order.length, draw);
      count.textContent = order.length > draw
        ? `Showing ${shown.toLocaleString()} of ${order.length.toLocaleString()} matching · ${subjects.length.toLocaleString()} in all`
        : `${order.length.toLocaleString()} of ${subjects.length.toLocaleString()}`;
    }

    search.addEventListener("input", paint);
    pick.addEventListener("input", paint);
    paint();
    // Every matching row, not the drawn ones: the cap is about first paint.
    exportBar(el, rows, (el.id || "roster").replace(/^dd-chart-/, ""), true);
    creditLine(el, opts && opts.credits);
  }

  //: A column's own name, which is what the reader knows it by. The pivot
  //: emits display labels, so this is usually the label already.
  function labelOf(name) {
    return String(name || "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  }

  function renderTable(el, data, credits, takeaway, back, config) {
    const groups = tablesIn(data);
    const slug = el.id.replace(/^dd-chart-/, "");
    if (takeaway) takeaway.hidden = false;
    if (!groups.length) {
      const note = document.createElement("p");
      note.className = "dd-note";
      note.textContent = "This visual has no tabular data to show.";
      el.replaceChildren(panelHead(takeaway, back), note);
      return;
    }
    el.replaceChildren(panelHead(takeaway, back));
    for (const { name, rows } of groups) {
      if (name && groups.length > 1) {
        const heading = document.createElement("h3");
        heading.className = "dd-table-name";
        heading.textContent = name;
        el.appendChild(heading);
      }
      // Above the table, not below it. A control for taking the data is
      // not something to find after scrolling past five hundred rows.
      //
      // One export per list rather than one for the page: a reader who
      // wants the county totals should not have to take the point layer
      // with them to get it. Every row, not the five hundred shown --
      // the cap is about what a page can render.
      //
      // Where the page offers its own downloads it offers the same CSV,
      // from the snapshot file rather than from the rows on screen, and
      // two buttons doing one thing is worse than either. The copy is
      // still ours: no server file is a clipboard.
      exportBar(el, rows, name ? `${slug}-${name}` : slug, !takeaway);
      el.appendChild(oneTable(rows, config));
    }
    creditLine(el, credits);
    if (!back) besidePager(el);
  }

  // "VIEW DATA" BESIDE THE PAGER. A table drawn as the visual itself has
  // its pager under the rows, and the figure's "View data" sits in the
  // footer under that: two rows of controls, the second holding one link
  // (report preview, 2026-12-26, the Missouri publishers table). While
  // the table has more than one page the link goes to the right end of
  // the pager row; with one page, back to the footer, beside the source
  // line. Each redraw replaces the pager and the link with it, so the
  // link is remembered per chart rather than looked up in the footer,
  // where it no longer is. Not with `back` set: then the link is the way
  // back, in the data panel's head.
  const pagerToggle = new WeakMap();

  // NOTHING MORE TO VIEW. "View data" opens every column of the visual's
  // rows as a table. On a chart that is the numbers behind a drawing; on a
  // table visual that hides none of its columns it is the same rows again,
  // under a second link (report preview, 2026-12-26, Table 4). Offered on
  // a table only when a column the author hid is in the data.
  function viewsMoreData(config, data) {
    if (!config || config.kind !== "table") return true;
    const hidden = new Set(csvOf(config.hidden_columns));
    if (!hidden.size) return false;
    return tablesIn(data).some(({ rows }) => {
      const first = rows.find((r) => r && typeof r === "object" && !Array.isArray(r));
      return Boolean(first) && columnsOf(first).some((c) => hidden.has(c));
    });
  }
  function besidePager(el) {
    const figure = el.closest ? el.closest("figure") : null;
    const footer = figure ? figure.querySelector(".dd-footer") : null;
    if (!footer) return;
    const toggle = footer.querySelector(".dd-toggle") || pagerToggle.get(el);
    if (!toggle) return;
    pagerToggle.set(el, toggle);
    const pagers = el.querySelectorAll(".dd-pager");
    const pager = pagers[pagers.length - 1];
    const place = () => {
      if (pager && !pager.hidden) pager.appendChild(toggle);
      else footer.appendChild(toggle);
    };
    if (pager) pager.onPages = place;
    place();
  }

  // A GEOID says what it is by how long it is. Making this a setting is
  // how a county map comes out blank: the control's default is `states`,
  // 5-digit codes join nothing, and the page says nothing about it.
  const LEVEL_BY_LENGTH = { 2: "states", 5: "counties", 7: "places", 11: "tracts" };

  function levelOfIds(ids) {
    const lengths = new Set(ids.map((id) => String(id).length));
    if (lengths.size === 1) {
      const only = LEVEL_BY_LENGTH[[...lengths][0]];
      if (only) return only;
    }
    // Mixed or unrecognised lengths: the longest wins, so a list of
    // counties with one state in it still draws counties rather than
    // refusing. Nothing recognisable at all falls back to counties, the
    // level almost every list in this corpus is.
    const known = [...lengths].map((n) => LEVEL_BY_LENGTH[n]).filter(Boolean);
    return known.length ? known[known.length - 1] : "counties";
  }

  // A basemap with chosen areas highlighted. No value, no scale, no
  // legend: an area is in the list or it is not.
  //
  // Drawn the way the story map is drawn, because they are the same kind
  // of picture and looked like two different products: the surrounding
  // states FILTERED OUT rather than left for the projection to crop, the
  // same `missing`/`boundary` palette, the same 0.62 aspect. Fitting a
  // projection to the data still draws everything else in the file --
  // Kansas and Illinois arrived around Missouri because they were in the
  // national counties topojson and nothing had excluded them.
  function renderLocator(el, config, rows, opts, t, width) {
    const key = config.area || config.geo_join;
    if (!key) {
      el.textContent = "Pick the column of area codes.";
      return;
    }
    const raw = rows.map((r) => r[key]).filter((v) => v != null && v !== "");
    if (!raw.length) {
      el.textContent = "No area codes in that column.";
      return;
    }
    const level = levelOfIds(raw.map((v) => pad(v, String(v).length)));
    const idLength = GEO_LEVELS[level].idLength;
    const ids = new Set(raw.map((v) => pad(v, idLength)));
    // A NAME, NOT A CODE. Hovering a county said "29019", which is the
    // join key and not an answer to the question somebody is asking by
    // hovering. Built whether or not the labels toggle is on: that toggle
    // decides whether names are DRAWN on the map, and a tooltip is not a
    // label.
    //
    // The data's own name column wins where there is one -- it is the
    // spelling whoever made the file chose. Otherwise the boundary file
    // carries `properties.name` for every county, state and place, which
    // is where "Boone" comes from when the upload is a bare list of codes.
    const labelBy = new Map();
    const nameKey = Object.keys(rows[0] || {}).find(
      (k) => k !== key && typeof rows[0][k] === "string");
    if (nameKey) {
      for (const r of rows) labelBy.set(pad(r[key], idLength), r[nameKey]);
    }
    const nameOf = (f) =>
      labelBy.get(String(f.id))
      || (f.properties && f.properties.name)
      || String(f.id);

    // GROUPS, WHERE THE DATA NAMES THEM. A list of counties is one set, and
    // one colour says so. A list of counties with the market each belongs to
    // is several sets, and drawn in one colour two neighbouring markets read
    // as one. With a "colour by" column each group takes a categorical slot,
    // in order of first appearance; past the palette's end the rest share the
    // grey "Other", as on every other chart here -- slots are never cycled.
    const groupKey = config.series;
    const groupBy = new Map();
    if (groupKey) {
      for (const r of rows) {
        const g = r[groupKey];
        if (g != null && g !== "") groupBy.set(pad(r[key], idLength), String(g));
      }
    }
    const groups = [...new Set(groupBy.values())];
    const groupOf = (f) => groupBy.get(String(f.id));
    const fillOf = (f) => {
      const i = groups.indexOf(groupOf(f));
      if (i < 0) return t.seqHigh;
      return i < t.series.length ? t.series[i] : t.other;
    };
    // A grouped area hovers as its own name and its group's: "Boone" alone
    // does not say which market it was coloured for.
    const tipOf = (f) => (groupOf(f) ? nameOf(f) + " · " + groupOf(f) : nameOf(f));

    Promise.all([
      boundaries(opts.geoBase, level, [...ids], opts.geoUrls),
      boundaries(opts.geoBase, "states", [...ids], opts.geoUrls),
    ]).then(([areas, states]) => {
      const homeStates = new Set([...ids].map((id) => id.slice(0, 2)));
      const frame = config.locator_frame;
      // What the map is OF. Everything else is dropped rather than drawn
      // and cropped, so no neighbouring state appears half-shown at the
      // edge.
      const inFrame = (f) =>
        frame === "nation" ? true
        : frame === "areas" ? ids.has(String(f.id))
        : homeStates.has(String(f.id).slice(0, 2));

      const base = areas.filter(inFrame);
      const outline = states.filter(
        (f) => frame === "nation" || homeStates.has(String(f.id)));
      const picked = base.filter((f) => ids.has(String(f.id)));
      if (!picked.length) {
        el.textContent =
          "None of those codes matched a " + level.replace(/s$/, "") + ".";
        return;
      }

      const height = Math.round(width * 0.62);
      let labelled = new Set();
      const marks = [
        // The basemap: every area in the frame, in the same grey an
        // unshaded county gets on a story map.
        Plot.geo(base, { fill: t.missing, stroke: t.boundary, strokeWidth: 0.6 }),
        // The highlights.
        Plot.geo(picked, {
          fill: groups.length ? fillOf : t.seqHigh,
          stroke: t.surface, strokeWidth: 0.6,
          title: tipOf, tip: true,
        }),
        // State lines last, over both, so the frame reads as one shape.
        Plot.geo(outline, { fill: "none", stroke: t.boundary, strokeWidth: 1.2 }),
      ];
      if (config.locator_labels) {
        // THE LABEL CARRIES ITS OWN GROUND, AND THAT GROUND IS THE PAGE.
        //
        // A county label sits on TWO grounds at once: the highlight it names,
        // and the basemap wherever the word is wider than the county, which on
        // a state map is most of them. No single ink reads on both, and a halo
        // is a way of not choosing. So the label gets a plate of its own.
        //
        // The plate is `t.surface` -- the page ground -- and NOT the highlight
        // colour. Drawing it in `t.seqHigh` was the first attempt and it is
        // wrong twice over. Over the county it names it vanishes, so the plate
        // does no work at all. And wherever the word overhangs the county, a
        // `seqHigh` rectangle sitting on the basemap READS AS ANOTHER
        // HIGHLIGHTED AREA: the map appears to highlight more counties than
        // the data holds, which is the one thing a locator must not do.
        // Highlight colour means "in the set", and a label is not in the set.
        //
        // On the page ground the ink is just `t.ink`, correct in both themes by
        // construction, with no luminance test to make and no halo.
        //
        // The plate is measured and inserted after layout, because its width is
        // the rendered width of the word and nothing knows that until the text
        // exists.
        //
        // A GROUP IS NAMED ONCE. Seven counties coloured as one market are
        // one thing to name, at the centre of the seven together; a label on
        // each would name the counties and leave the market unnamed.
        const named = groups.length
          ? groups.map((g) => ({
            name: g,
            at: d3.geoCentroid({
              type: "FeatureCollection",
              features: picked.filter((f) => groupOf(f) === g),
            }),
          })).filter((d) => Number.isFinite(d.at[0]))
            .concat(picked.filter((f) => !groupOf(f))
              .map((f) => ({ name: nameOf(f), at: d3.geoCentroid(f) })))
          : picked.map((f) => ({ name: nameOf(f), at: d3.geoCentroid(f) }));
        labelled = new Set(named.map((d) => d.name));
        marks.push(Plot.text(named, {
          text: "name",
          fontSize: 10,
          fontWeight: 500,
          fill: t.ink,
          x: (d) => d.at[0], y: (d) => d.at[1],
        }));
      }
      const figure = Plot.plot({
        width, height,
        projection: {
          type: "albers-usa",
          domain: { type: "FeatureCollection", features: base },
        },
        marks,
        style: { background: "transparent", color: t.ink },
      });
      // IN THE DOCUMENT FIRST. `getBBox` on a detached node reports nothing,
      // so measuring before the figure is mounted silently plates nothing.
      el.replaceChildren(figure);
      // A group's name stands beside its areas in plain ink, with no plate:
      // eight plates on eight colours hid the areas they named.
      if (config.locator_labels && groups.length) besideLabels(figure, labelled);
      else if (config.locator_labels) plateLabels(figure, labelled, t);
      // Colours that mean something need a key. With the labels on the map
      // each group is named where it stands, and a key would say it twice.
      else if (groups.length) {
        const shown = groups.filter((g) => picked.some((f) => groupOf(f) === g));
        const slots = shown.filter((g) => groups.indexOf(g) < t.series.length);
        const domain = slots.length < shown.length ? slots.concat(["Other"]) : slots;
        el.prepend(swatchLegend(domain, domain.map((g) =>
          (g === "Other" && slots.length < shown.length
            ? t.other : t.series[groups.indexOf(g)]))));
      }
    }).catch((err) => { el.textContent = String(err.message || err); });
  }

  //: The plate behind each locator label: a rounded rect in the PAGE SURFACE,
  //: sized to the word it sits under, inserted behind it.
  //:
  //: Never the highlight colour. A plate in `t.seqHigh` is invisible over the
  //: county it names, and over the basemap it reads as one more highlighted
  //: area -- the map then claims counties the data does not.
  //:
  //: Measured rather than guessed -- `getBBox` is the only thing that knows how
  //: wide "Fredericktown" came out in the reader's own font. A locator draws no
  //: axes, so every `text` in the figure is a label, but they are matched
  //: against the names anyway rather than assumed.
  const PLATE_PAD_X = 3.5;
  const PLATE_PAD_Y = 1.5;

  //: A group's label stands BESIDE its areas, in plain ink on the basemap.
  //:
  //: Tried below the group first, then above, right and left: the first place
  //: where the word touches no highlighted area, no other label and stays in
  //: the figure. Where none is free the label keeps its place at the centre.
  function besideLabels(figure, names) {
    const marks = figure.querySelectorAll('g[aria-label="geo"]');
    const areas = marks.length > 1 ? [...marks[1].querySelectorAll("path")] : [];
    const boxes = areas.map((p) => { try { return p.getBBox(); } catch { return null; } })
      .filter((b) => b && b.width);
    const view = figure.viewBox.baseVal;
    const hits = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width
      && a.y < b.y + b.height && b.y < a.y + a.height;
    const placed = [];
    for (const node of figure.querySelectorAll("text")) {
      if (!names.has(node.textContent)) continue;
      let own;
      try { own = node.getBBox(); } catch { continue; }
      const at = /translate\(([-\d.]+)[ ,]([-\d.]+)\)/.exec(node.getAttribute("transform") || "");
      if (!own || !own.width || !at) continue;
      const cx = +at[1], cy = +at[2], w = own.width, h = own.height, gap = 3;
      // The group's own extent: every highlighted area the same colour as the one under the centre.
      const under = areas.filter((p) => {
        const b = p.getBBox();
        return cx >= b.x && cx <= b.x + b.width && cy >= b.y && cy <= b.y + b.height;
      })[0];
      const fill = under && under.getAttribute("fill");
      const mine = areas.filter((p) => fill && p.getAttribute("fill") === fill).map((p) => p.getBBox());
      if (!mine.length) continue;
      const x0 = Math.min(...mine.map((b) => b.x)), x1 = Math.max(...mine.map((b) => b.x + b.width));
      const y0 = Math.min(...mine.map((b) => b.y)), y1 = Math.max(...mine.map((b) => b.y + b.height));
      const mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
      const tries = [
        [mx, y1 + gap + h / 2], [mx, y0 - gap - h / 2],
        [x1 + gap + w / 2, my], [x0 - gap - w / 2, my],
      ];
      for (const [x, y] of tries) {
        const box = { x: x - w / 2, y: y - h / 2, width: w, height: h };
        if (box.x < view.x || box.y < view.y || box.x + w > view.x + view.width
          || box.y + h > view.y + view.height) continue;
        if (boxes.some((b) => hits(box, b)) || placed.some((b) => hits(box, b))) continue;
        node.setAttribute("transform", "translate(" + x + "," + y + ")");
        placed.push(box);
        break;
      }
    }
  }

  function plateLabels(figure, names, t) {
    for (const node of figure.querySelectorAll("text")) {
      if (!names.has(node.textContent)) continue;
      let box;
      try { box = node.getBBox(); } catch { continue; }
      if (!box || !box.width) continue;
      const plate = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      // Plot positions each label with its OWN `transform`, so `getBBox` comes
      // back in that label's local space -- centred on the origin, not on the
      // county. A sibling rect without the transform lands at the figure's
      // corner, which is where all thirteen of them stacked up.
      const placement = node.getAttribute("transform");
      if (placement) plate.setAttribute("transform", placement);
      plate.setAttribute("x", box.x - PLATE_PAD_X);
      plate.setAttribute("y", box.y - PLATE_PAD_Y);
      plate.setAttribute("width", box.width + PLATE_PAD_X * 2);
      plate.setAttribute("height", box.height + PLATE_PAD_Y * 2);
      plate.setAttribute("rx", 2);
      plate.setAttribute("fill", t.surface);
      // A hairline edge, so the plate separates from the basemap grey without
      // competing with the county lines it crosses.
      plate.setAttribute("stroke", t.boundary);
      plate.setAttribute("stroke-width", 0.5);
      node.parentNode.insertBefore(plate, node);
    }
  }

  function renderMap(el, config, rows, opts, t, width) {
    const Plot = global.Plot;
    const level = GEO_LEVELS[config.geo_level] ? config.geo_level : "states";
    const idLength = GEO_LEVELS[level].idLength;
    const joinIds = config.geo_join
      ? rows.map((r) => pad(r[config.geo_join], idLength))
      : [];
    boundaries(opts.geoBase, level, joinIds, opts.geoUrls).then((features) => {
      const marks = [];
      let colorOpt;

      if (config.kind === "choropleth") {
        if (!config.geo_join || !config.geo_value) {
          el.textContent = "Pick the FIPS/GEOID column and the value column.";
          return;
        }
        rows = coerce(rows.slice(), config.geo_value);
        const byId = new Map(
          rows.map((r) => [pad(r[config.geo_join], idLength), r]));
        const joined = features.filter((f) => byId.has(f.id));
        const value = (f) => {
          const row = byId.get(f.id);
          return row ? row[config.geo_value] : null;
        };
        colorOpt = {
          type: "quantize",
          n: 7,
          tickFormat: ".3~g",
          range: config.geo_palette === "diverging"
            ? divergingRamp(t.divLow, t.divMid, t.divHigh, 7)
            : quantizeRamp(t.seqLow, t.seqHigh, 7),
          legend: true,
          label: config.geo_value,
        };
        marks.push(Plot.geo(features, {
          fill: (f) => (byId.has(f.id) ? value(f) : undefined),
          stroke: t.boundary, strokeWidth: 0.5,
        }));
        marks.push(Plot.geo(joined, {
          fill: value, stroke: t.surface, strokeWidth: 0.5, tip: true,
          channels: {
            name: (f) => f.properties.name || f.properties.NAME || f.id,
          },
        }));
        // Tract- and place-scale maps are unreadable at national extent:
        // they always fit to the joined features.
        var domainFeatures =
          (config.geo_fit || GEO_LEVELS[level].perState) && joined.length
            ? joined
            : null;
      } else {
        marks.push(Plot.geo(features, {
          fill: t.missing, stroke: t.boundary, strokeWidth: 0.5,
        }));
      }

      // Point layer: the points kind, or lat/lon on top of a choropleth.
      if (config.lat && config.lon) {
        rows = coerce(coerce(rows.slice(), config.lat), config.lon);
        const dot = {
          x: config.lon, y: config.lat, r: config.size || 4,
          fill: t.series[0], stroke: t.surface, strokeWidth: 1,
          fillOpacity: 0.85, tip: true,
        };
        if (config.size) rows = coerce(rows, config.size);
        if (config.label) dot.channels = { name: config.label };
        marks.push(Plot.dot(rows, dot));
      }

      const projection = domainFeatures
        ? { type: "albers", domain:
            { type: "FeatureCollection", features: domainFeatures } }
        : "albers-usa";
      const plot = Plot.plot({
        width,
        height: Math.round(width * 0.62),
        projection,
        style: { background: "transparent", color: t.ink,
                 fontFamily: FONT },
        color: colorOpt,
        marks,
      });
      el.replaceChildren(plot);
    }, unavailable(el, " for this level (infra/fetch_boundaries.sh adds states)."))
      .catch(undrawable(el));
  }

  // A one-hue quantized ramp between two endpoints, in sRGB-linear steps.
  // EVENLY SPACED IN PERCEIVED LIGHTNESS, not in raw sRGB. Stepping the
  // hex channels linearly does not step the eye linearly: the middle of
  // a light-to-dark ramp moves far faster than its ends, so with ten
  // bands the palest three were nearly one colour while the darkest were
  // wastefully far apart. Measured on the four themes, the worst
  // adjacent pair at ten bands was 0.024 of relative luminance; even
  // spacing makes every pair 0.071, which is roughly three times the
  // separation and better than FOUR bands managed before.
  //
  // Every colour still sits on the same straight line between the two
  // endpoints, so the ramp stays one hue family -- only where along that
  // line each step lands has changed.
  function quantizeRamp(low, high, n) {
    const parse = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
    const [a, b] = [parse(low), parse(high)];
    const at = (k) => a.map((v, j) => v + (b[j] - v) * k);
    const lum = (rgb) => {
      const lin = rgb.map((v) => {
        const c = v / 255;
        return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
      });
      return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
    };
    const [lo, hi] = [lum(at(0)), lum(at(1))];
    // The position on the line whose luminance is `target`. Bisection
    // rather than an inverse: luminance along the line is monotonic but
    // has no closed form worth writing, and twenty halvings put it well
    // inside a rounding error of one 8-bit channel.
    const solve = (target) => {
      let lowK = 0;
      let highK = 1;
      for (let i = 0; i < 20; i += 1) {
        const mid = (lowK + highK) / 2;
        const here = lum(at(mid));
        if (hi > lo ? here < target : here > target) lowK = mid;
        else highK = mid;
      }
      return (lowK + highK) / 2;
    };
    return Array.from({ length: n }, (_, i) => {
      const k = n === 1 ? 0 : solve(lo + ((hi - lo) * i) / (n - 1));
      const rgb = at(k).map((v) => Math.round(v));
      return "#" + rgb.map((v) => v.toString(16).padStart(2, "0")).join("");
    });
  }

  // A pointer-driven tooltip: hover on desktop, tap on touch, click to
  // pin so a value stays readable. One per chart container.
  // `clear`, when given, returns the marks the tip must not cover. The tip
  // then leaves the pointer and docks in whichever corner of the drawing
  // holds the fewest of them -- on a state map, a corner the state's shape
  // leaves empty -- so pointing at one mark never hides its neighbours.
  function tooltip(el, clear) {
    if (getComputedStyle(el).position === "static") el.style.position = "relative";
    let node = el.querySelector(".dd-tip");
    if (!node) {
      node = document.createElement("div");
      node.className = "dd-tip";
      node.hidden = true;
      el.appendChild(node);
    }
    let pinned = false;
    let last = null;
    const dock = () => {
      const box = el.getBoundingClientRect();
      const svg = el.querySelector("svg");
      const area = svg ? svg.getBoundingClientRect() : box;
      const w = node.offsetWidth, h = node.offsetHeight, pad = 6;
      const centres = Array.from(clear(), (m) => {
        const r = m.getBoundingClientRect();
        return [r.left + r.width / 2, r.top + r.height / 2];
      });
      const right = Math.max(area.left, area.right - w - 4);
      const bottom = Math.max(area.top, area.bottom - h - 4);
      // Last, over the key: on a phone the map has no empty corner the
      // size of a tip, and the key above it is as tall as one.
      const corners = [[right, area.top + 4], [area.left + 4, bottom],
        [area.left + 4, area.top + 4], [right, bottom],
        [Math.max(box.left, box.right - w - 4), box.top + 4]];
      const covered = ([x, y]) => centres.filter(([cx, cy]) =>
        cx > x - pad && cx < x + w + pad && cy > y - pad && cy < y + h + pad).length;
      let best = corners[0], least = Infinity;
      corners.forEach((c) => {
        const n = covered(c);
        if (n < least) { best = c; least = n; }
      });
      node.style.left = best[0] - box.left + "px";
      node.style.top = best[1] - box.top + "px";
    };
    let docked = null;
    const place = (event) => {
      if (clear) {
        // Once per tip, not per pointer move: the corner depends on the
        // tip's size, and the marks do not move under it.
        if (docked !== last) { dock(); docked = last; }
        return;
      }
      const box = el.getBoundingClientRect();
      const x = event.clientX - box.left;
      const y = event.clientY - box.top;
      node.style.left =
        Math.max(4, Math.min(x + 14, box.width - node.offsetWidth - 8)) + "px";
      node.style.top = Math.max(4, y - node.offsetHeight - 12) + "px";
    };
    return {
      show(html, event) {
        if (pinned) return;
        // Rewriting the HTML on every pointer move forced a reflow per
        // move; the same datum is the same tooltip.
        if (html !== last) { node.innerHTML = html; last = html; }
        node.hidden = false;
        place(event);
      },
      move(event) { if (!pinned) place(event); },
      hide() { if (!pinned) node.hidden = true; },
      pin(html, event) {
        pinned = false;
        this.show(html, event);
        pinned = true;
        node.classList.add("pinned");
      },
      unpin() {
        pinned = false;
        node.classList.remove("pinned");
        node.hidden = true;
      },
      isPinned() { return pinned; },
      node,
    };
  }

  const fmt = (v) =>
    typeof v === "number"
      ? (Number.isInteger(v)
          ? v.toLocaleString()
          : v.toLocaleString(undefined, { maximumFractionDigits: 4 }))
      : String(v == null ? "\u2014" : v);

  // Tooltip content is built as an HTML string and set with innerHTML,
  // so everything from the payload passes through here as text: outlet
  // names, owners, websites, notes and uploaded CSV columns all reach a
  // tooltip, and embeds are served from the site's own origin.
  const esc = (v) => String(v).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function tipRow(label, value) {
    return `<span class="dd-tip-k">${esc(label)}</span>` +
           `<span class="dd-tip-v">${esc(fmt(value))}</span>`;
  }

  function tipHead(text) {
    return `<strong>${esc(text)}</strong>`;
  }

  // Hover/tap/pin plus sibling dimming for a d3 selection. The tooltip
  // node is kept out of the way of replaceChildren by callers.
  function interactive(sel, tip, html, opts) {
    const group = (opts && opts.group) || null;
    const related = (opts && opts.related) || null;
    // `backdrop` is what the marks are drawn over. It fades with the
    // unrelated marks, so the ones kept stand out from the ground as well
    // as from their neighbours.
    const backdrop = (opts && opts.backdrop) || null;
    // `mark(node, on)` restyles a kept mark while it is isolated, and puts
    // it back: fading the rest was not enough to make the kept ones read.
    const mark = (opts && opts.mark) || null;
    const undim = () => {
      if (group) group.style("opacity", null);
      if (group && mark) group.each(function () { mark(this, false); });
      if (backdrop) backdrop.style("opacity", null);
    };
    const isolate = (target) => {
      if (group && related) {
        group.style("opacity", (other) => (related(target, other) ? 1 : (mark ? 0.1 : 0.15)));
        if (mark) group.each(function (other) { mark(this, related(target, other)); });
        if (backdrop) backdrop.style("opacity", 0.55);
      }
    };
    // Entering a mark shows its tooltip and dims its siblings; moving
    // over it only moves the tooltip. Isolating on every move restyled
    // every path in the group -- all 1,654 tracts -- per pixel.
    sel
      .style("cursor", "pointer")
      .on("pointerenter", function (event, d) {
        tip.show(html(d, this), event);
        if (!tip.isPinned()) isolate(d);
      })
      .on("pointermove", (event) => tip.move(event))
      .on("pointerleave", () => {
        tip.hide();
        if (!tip.isPinned()) undim();
      })
      .on("click", function (event, d) {
        event.stopPropagation();
        if (tip.isPinned()) {
          tip.unpin();
          undim();
        } else {
          tip.pin(html(d, this), event);
          isolate(d);
        }
      });
  }

  // Per-slice label ink: black or white by the fill's relative luminance.
  function inkOn(hex) {
    const [r, g, b] = [1, 3, 5].map((i) =>
      parseInt(hex.slice(i, i + 2), 16) / 255);
    const lin = (v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b) > 0.4
      ? "#0b0b0b" : "#ffffff";
  }

  function htmlLegend(el, domain, colors) {
    el.appendChild(legend(domain.map((d, i) => [d, colors[i]])));
  }

  // Slot colors for a name list, gray for the fold bucket.
  function slotColors(domain, t) {
    return domain.map((d, i) =>
      d === "Other" ? t.other : t.series[i % t.series.length]);
  }

  // The svg every d3 chart starts from. Centred, the origin is in the
  // middle and the donut, chord and arc draw around it; the maps draw
  // from the top left as a block, so the svg does not sit on a text
  // baseline with a gap under it.
  function svgRoot(width, height, t, opts) {
    const centred = !(opts && opts.centred === false);
    return d3.create("svg")
      .attr("width", width).attr("height", height)
      .attr("viewBox", centred
        ? [-width / 2, -height / 2, width, height]
        : [0, 0, width, height])
      .attr("style",
        "max-width:100%;height:auto;" + (centred ? "" : "display:block;") +
        "font-family:" + FONT + ";font-size:12px" +
        (centred ? ";color:" + t.ink : ""));
  }

  // Parts of a whole. Aggregates y by x, folds past five slices, labels
  // What a stacked segment is, and what it is of.
  //
  // A stack says "part of a whole" and the hover said only one of the
  // two. On a percent stack it was worse than incomplete: `expand`
  // replaces the value with a fraction of its column, so the tip read
  // "Articles (%) 42" and the 420 articles behind it were nowhere on the
  // chart -- no way to tell a small share of a large county from a large
  // share of a small one.
  //
  // Both in one line, which is what the donut has always done: its slices
  // report the value and the share together.
  //
  // The composed line replaces the value channel rather than sitting
  // beside it. Two lines, one of them a bare fraction of the other, read
  // as two numbers that disagree.
  function shareInTip(enc, rows, keyColumn, valueColumn, axis) {
    const whole = new Map();
    for (const row of rows) {
      const key = row[keyColumn];
      whole.set(key, (whole.get(key) || 0) + (+row[valueColumn] || 0));
    }
    enc.channels = {
      ...(enc.channels || {}),
      [valueColumn]: (row) => {
        const value = +row[valueColumn] || 0;
        const of = whole.get(row[keyColumn]) || 0;
        const share = of ? (100 * value) / of : 0;
        return `${value.toLocaleString()} (${share.toFixed(1)}%)`;
      },
    };
    enc.tip = { ...(enc.tip || {}), format: { [axis]: false } };
    return enc;
  }

  // the slices that have room and legends the rest; total in the hole.
  function renderDonut(el, config, rows, t, width) {
    const d3 = global.d3;
    const x = config.x, y = config.y;
    if (!x || !y) { el.textContent = "Pick the category and value columns."; return; }
    rows = coerce(rows.slice(), y);
    let entries = [...d3.rollup(
      rows, (v) => d3.sum(v, (r) => +r[y] || 0), (r) => r[x])];
    entries.sort((a, b) => b[1] - a[1]);
    if (entries.length > 5) {
      entries = [...entries.slice(0, 5),
        ["Other", d3.sum(entries.slice(5), (e) => e[1])]];
    }
    const domain = entries.map((e) => e[0]);
    const colors = slotColors(domain, t);
    const total = d3.sum(entries, (e) => e[1]);
    const R = Math.min(width, 440) / 2 - 8;
    const svg = svgRoot(width, 2 * R + 16, t);
    const arcs = d3.pie().value((e) => e[1]).sort(null).padAngle(0.01)(entries);
    const shape = d3.arc().innerRadius(R * 0.62).outerRadius(R);
    const slices = svg.append("g").selectAll("path").data(arcs).join("path")
      .attr("d", shape)
      .attr("fill", (d, i) => colors[i])
      .attr("stroke", t.surface).attr("stroke-width", 2);
    const labelAt = d3.arc().innerRadius(R * 0.81).outerRadius(R * 0.81);
    svg.append("g").selectAll("text")
      .data(arcs.filter((d) => d.endAngle - d.startAngle > 0.35)).join("text")
      .attr("transform", (d) => `translate(${labelAt.centroid(d)})`)
      .attr("text-anchor", "middle").attr("dy", "0.35em")
      .attr("fill", (d) => inkOn(colors[arcs.indexOf(d)]))
      .text((d) => `${(100 * d.data[1] / total).toFixed(0)}%`);
    svg.append("text").attr("text-anchor", "middle").attr("dy", "-0.2em")
      .attr("fill", "currentColor").attr("font-size", 22)
      .text(total.toLocaleString());
    svg.append("text").attr("text-anchor", "middle").attr("dy", "1.4em")
      .attr("fill", t.muted).text(config.ylabel || y);
    el.replaceChildren();
    htmlLegend(el, domain, colors);
    el.appendChild(svg.node());
    const tip = tooltip(el);
    interactive(slices, tip, (d) =>
      tipHead(d.data[0]) +
      tipRow(config.ylabel || "value", d.data[1]) +
      tipRow("share", (100 * d.data[1] / total).toFixed(1) + "%"),
      { group: slices, related: (target, other) => target === other });
  }

  // Shared: fold a from/to edge list to at most eight named groups.
  function edgeGroups(rows, from, to, fixed, pin) {
    const order = [];
    for (const r of rows) {
      for (const v of [r[from], r[to]]) {
        if (v != null && v !== "" && !order.includes(v)) order.push(v);
      }
    }
    // A pinned taxonomy is a closed vocabulary somebody chose on purpose,
    // so every one of its categories keeps its own arc and its own place
    // in the ring. Folding applies to open-ended data, where an eight-hue
    // palette is the limit; applied here it invented an "Other" that is
    // not a CIN need and quietly merged two that are.
    //
    // A value the taxonomy does not list still gets its own arc rather
    // than being swept up -- if the data disagrees with the vocabulary,
    // that is worth seeing, not hiding.
    if (fixed && fixed.length) {
      const known = new Set(fixed);
      const present = new Set(order);
      return {
        names: [
          ...fixed.filter((n) => present.has(n)),
          ...order.filter((n) => !known.has(n)),
        ],
        fold: (v) => v,
      };
    }
    if (order.length <= 8) return { names: order, fold: (v) => v };
    // The subject is kept whatever its position. Folding is by order of
    // APPEARANCE, which is arbitrary relative to what a chart is about: a
    // study of three counties lost one of them to "Other" because its
    // largest flow happened to sort ninth.
    const pinned = (pin || []).filter((n) => order.includes(n));
    const rest = order.filter((n) => !pinned.includes(n));
    const room = Math.max(0, 8 - pinned.length);
    const kept = [...pinned, ...rest.slice(0, room)];
    const keep = new Set(kept);
    return {
      names: [...kept, "Other"],
      fold: (v) => (keep.has(v) ? v : "Other"),
    };
  }

  // Flows between groups. Identity is carried by the labels on every
  // group arc — color is redundant there, so the eight-slot order holds.
  // A small stable hash, so the ids a chart mints for its own defs do not
  // collide with another chart's on the same page.
  //: One per flow map drawn, so two on a page cannot mint the same
  //: marker id. Module scope rather than a property of the export,
  //: which is not assigned until the end of this file.
  let arrowSeq = 0;

  // An id no other chart on the page can mint. SVG resolves url(#id)
  // across the whole document, so a clip path named by width and county
  // count, or a chord's text paths named by a hash of its categories,
  // collided whenever two charts of one shape shared a page.
  let uidSeq = 0;
  function uid(prefix) {
    return `${prefix}-${(uidSeq += 1)}`;
  }

  // Trim each label to the room it was given, measuring rather than
  // estimating. A character-width guess was what let the text run past
  // the end of its path, where SVG cuts it without a mark -- the reader
  // cannot tell a truncated name from a short one.
  //
  // Must run with the node in the document: getComputedTextLength on a
  // detached element returns zero, and everything would "fit".
  function fitLabels(svgNode) {
    svgNode.querySelectorAll("text[data-room]").forEach((text) => {
      const room = parseFloat(text.getAttribute("data-room"));
      const path = text.querySelector("textPath");
      const full = path.textContent;
      if (text.getComputedTextLength() <= room) return;
      // Nothing legible fits. Better nothing than "E…" -- the tooltip and
      // the table still carry the name.
      let n = full.length;
      while (n > 3) {
        n -= 1;
        path.textContent = full.slice(0, n).trimEnd() + "\u2026";
        if (text.getComputedTextLength() <= room) return;
      }
      text.remove();
    });
  }

  // Who held each newsroom, year by year (docs/OWNERSHIP_OVER_YEARS.md).
  //
  // Not the sankey beneath, and not d3-sankey's layout: that one places
  // nodes to shorten its links, so a holder would sit at a different
  // height in every column. Here a column is a year, a holder keeps one
  // row for the whole chart, and its band is as thick as the newsrooms
  // it held at the end of that year. The feed (visuals.ownership) says
  // who held what and which row each holder is drawn in; this decides
  // only pixels.
  //
  // The graph, without drawing it. A branch is the newsrooms with the
  // same holder in every period: drawn as one ribbon, so a band shows
  // the purchases that built it.
  function ownerSankeyGraph(data) {
    const meta = (data && data.meta) || {};
    const periods = meta.periods || [];
    const holders = (data && data.holders) || [];
    const index = new Map(holders.map((h, i) => [h.holder, i]));
    const found = new Map();
    for (const row of (data && data.newsrooms) || []) {
      const seq = periods.map((p) => {
        const at = index.get(row[p]);
        return at === undefined ? -1 : at;
      });
      if (seq.every((s) => s < 0)) continue;
      const key = seq.join(",");
      let branch = found.get(key);
      if (!branch) { branch = { seq, n: 0, names: [] }; found.set(key, branch); }
      branch.n += 1;
      branch.names.push(row.Newsroom || "");
    }
    const branches = [...found.values()];
    const counts = holders.map(() => new Array(periods.length).fill(0));
    for (const b of branches)
      b.seq.forEach((h, k) => { if (h >= 0) counts[h][k] += b.n; });
    return {
      periods, holders, counts, branches,
      labels: meta.labels || periods,
      focus: holders.findIndex((h) => h.kind === "focus"),
      noun: meta.noun || "newsroom",
    };
  }

  // Where a branch sits inside its holder's band at column `k`.
  //
  // What leaves upward is stacked on top, the first to go uppermost; what
  // leaves downward at the foot, the first to go lowest; what stays is
  // between them in the order it arrived. A ribbon then leaves from the
  // edge nearest where it is going and crosses nothing of its own band.
  function ownerSankeyKey(seq, h, k) {
    const end = seq.length - 1;
    let a = k, b = k;
    while (a > 0 && seq[a - 1] === h) a--;
    while (b < end && seq[b + 1] === h) b++;
    const next = b < end ? seq[b + 1] : -1;
    const prev = a > 0 ? seq[a - 1] : -1;
    if (next < 0) return [1, a, prev, ...seq];
    if (next < h) return [0, b, prev, ...seq];
    return [2, -b, prev, ...seq];
  }

  // Every band's top and every branch's top in every column, for a
  // thickness per newsroom (`unit`) and a line height (`lead`). A row is
  // a whole number of lines, so a name always has a line to sit on.
  //
  // A BRANCH KEEPS ITS PLACE IN A BAND. Each run of years a branch spends
  // with a holder is given one offset inside that holder's row, once, and
  // holds it from its first year there to its last. Restacking the band
  // every year closed the gap a departed branch left, so the nine papers
  // Rust kept bent upward the year four others were sold -- a bend a
  // reader takes for an event. A departed branch now leaves its space
  // empty, and what stays is a straight bar.
  //
  // Runs are placed in the order of `ownerSankeyKey`, each below every
  // run already placed that shares a year with it. Nothing placed is
  // ever moved, and a row is as tall as the most it ever reaches.
  function ownerSankeyLayout(graph, unit, lead, top) {
    const { holders, branches, periods } = graph;
    const NC = periods.length;
    const less = (p, q) => {
      for (let i = 0; i < p.length; i++) if (p[i] !== q[i]) return p[i] - q[i];
      return 0;
    };
    const runs = holders.map(() => []);
    branches.forEach((b) => {
      for (let k = 0; k < NC; k++) {
        const h = b.seq[k];
        if (h < 0 || (k > 0 && b.seq[k - 1] === h)) continue;
        let to = k;
        while (to < NC - 1 && b.seq[to + 1] === h) to++;
        runs[h].push({ branch: b, from: k, to, tall: b.n * unit,
                       key: ownerSankeyKey(b.seq, h, k), at: 0 });
      }
    });
    const tall = holders.map(() => 0);
    runs.forEach((mine, h) => {
      mine.sort((p, q) => less(p.key, q.key));
      mine.forEach((run, i) => {
        for (let j = 0; j < i; j++) {
          const other = mine[j];
          if (other.from <= run.to && run.from <= other.to)
            run.at = Math.max(run.at, other.at + other.tall);
        }
        tall[h] = Math.max(tall[h], run.at + run.tall);
      });
    });
    const slot = new Array(holders.length).fill(top);
    const rows = [];
    holders.forEach((h, i) => { (rows[h.row] = rows[h.row] || []).push(i); });
    let y = top, before = null;
    rows.forEach((members) => {
      // Half a line of air around the focus and what left it, so the
      // sellers above and below read as two groups.
      const group = holders[members[0]].kind === "holder" ? "holder" : "focus";
      if (before !== null && group !== before) y += lead * 0.5;
      before = group;
      const most = Math.max(...members.map((i) => tall[i]));
      const lines = Math.max(1, Math.ceil((most + 2) / lead - 1e-9));
      members.forEach((i) => {
        slot[i] = y + (lines === 1 ? (lead - tall[i]) / 2 : 1);
      });
      y += lines * lead;
    });
    // Where a holder's band is in a year: from the top of its uppermost
    // branch there to the foot of its lowest. Names and counts sit on
    // the middle of that, not of the row, which may be part empty.
    const reach = holders.map(() => new Array(NC).fill(null));
    branches.forEach((b) => { b.y = new Array(NC).fill(null); });
    runs.forEach((mine, h) => {
      mine.forEach((run) => {
        const at = slot[h] + run.at;
        for (let k = run.from; k <= run.to; k++) {
          run.branch.y[k] = at;
          const was = reach[h][k];
          reach[h][k] = was
            ? [Math.min(was[0], at), Math.max(was[1], at + run.tall)]
            : [at, at + run.tall];
        }
      });
    });
    return { slot, tall, reach, height: y };
  }

  // Where a dividing line is drawn inside a band, and which way it fades.
  //
  // A BAND READS AS SOLID. An edge on every ribbon ruled a band into
  // strips for its whole length, so nine papers one owner kept for eight
  // years looked like nine things happening. The line between two
  // ribbons is worth drawing only where it explains a branch: it fades
  // in over the year before the two part, and fades out over the year
  // after they come together.
  //
  // Two ribbons are together over a year-to-year segment when one
  // holder has both at each end and they touch at each end -- a gap a
  // departed branch left is not a boundary between them. The chart's
  // own edges are not branches: nothing fades in toward the last column
  // or out from the first.
  function ownerSankeyDividers(graph, unit) {
    const { branches, periods } = graph;
    const last = periods.length - 1;
    const touch = (a, b, k) =>
      a.seq[k] >= 0 && a.seq[k] === b.seq[k] && a.y[k] !== null && b.y[k] !== null
      && Math.abs(a.y[k] + a.n * unit - b.y[k]) < 0.01;
    const together = (a, b, k) =>
      k >= 0 && k < last && touch(a, b, k) && touch(a, b, k + 1);
    const out = [];
    for (let k = 0; k < last; k++) {
      for (const upper of branches) {
        for (const lower of branches) {
          if (upper === lower || !together(upper, lower, k)) continue;
          const parting = k + 1 < last && !together(upper, lower, k + 1);
          const joined = k > 0 && !together(upper, lower, k - 1);
          if (!parting && !joined) continue;
          out.push({
            k, upper, lower,
            y0: lower.y[k], y1: lower.y[k + 1],
            fade: parting && joined ? "both" : parting ? "in" : "out",
          });
        }
      }
    }
    return out;
  }

  function renderOwnerSankey(el, config, data, t, width) {
    const d3 = global.d3;
    const graph = ownerSankeyGraph(data);
    const { holders, counts, branches, periods, labels, noun, focus } = graph;
    const NC = periods.length, last = NC - 1;
    if (!branches.length || focus < 0 || NC < 2) {
      el.textContent = "No ownership to draw.";
      return;
    }
    // One holder in colour, a slot of the visual's palette so it follows
    // the theme; everybody else one warm grey. Told apart by their rows
    // and their names, not by hue.
    const dark = inkOn(t.surface) === "#ffffff";
    const picked = parseInt(config.focus_colour, 10);
    const gold = t.series[(picked >= 1 && picked <= t.series.length ? picked : 1) - 1];
    const grey = dark ? "#55534d" : "#c9c6bc";
    const stub = dark ? "#6b6962" : "#b9b6ab";
    const dotGrey = "#8f8c82";
    const tone = (h) => (h === focus ? gold : grey);
    const many = (n) => `${n.toLocaleString()} ${noun}${n === 1 ? "" : "s"}`;

    const fs = width >= 560 ? 12 : 11;
    const big = fs + 1;
    const lead = Math.round(fs * 1.5);
    const unit = Math.max(2.5, Math.min(5, width / 220));
    const lay = ownerSankeyLayout(graph, unit, lead, fs + 14);
    const height = Math.ceil(lay.height + 8);
    const svg = svgRoot(width, height, t, { centred: false });
    // In the document before anything is measured: a detached svg
    // measures every label as zero wide (see renderSankey).
    el.replaceChildren(svg.node());

    // What is written where. Worked out before the columns are placed,
    // because the names at each end are what decide how wide the columns
    // can be.
    const span = (h) => {
      const at = counts[h].map((n, k) => (n ? k : -1)).filter((k) => k >= 0);
      return [at[0], at[at.length - 1]];
    };
    const mid = (h, k) => (lay.reach[h][k][0] + lay.reach[h][k][1]) / 2;
    const texts = [];
    holders.forEach((holder, h) => {
      const [k0, k1] = span(h);
      if (k0 === undefined) return;
      const name = holder.holder;
      if (holder.kind === "exit") {
        const n = counts[h][k0];
        texts.push({ h, k: k0, side: k0 === last ? "right" : "in", y: mid(h, k0),
          size: fs - 0.5, parts: [{ text: n > 1 ? `${name} (${n})` : name }] });
        return;
      }
      const owns = k1 === last;
      const mine = h === focus;
      // Present from the first column: named at the left, on its band.
      // Bold if it still holds something at the right edge.
      if (k0 === 0) {
        texts.push({ h, k: 0, side: "left", y: mid(h, 0), size: owns ? big : fs,
          parts: [{ text: name, bold: owns, fill: mine ? gold : null }] });
      } else if (!mine) {
        // Arrived later: named just above where its band starts.
        texts.push({ h, k: k0, side: "in", y: lay.reach[h][k0][0] - fs * 0.75,
          size: fs - 0.5, parts: [{ text: name }] });
      }
      if (mine && k0 !== 0) {
        texts.push({ h, k: last, side: "right", y: mid(h, last), size: big,
          parts: [{ text: counts[h][last].toLocaleString() + " ", size: fs },
                  { text: name, bold: true, fill: gold }] });
      } else if (owns) {
        texts.push({ h, k: last, side: "right", y: mid(h, last), size: fs,
          parts: [{ text: mine ? many(counts[h][last])
                               : `Still owns ${many(counts[h][last])}` }] });
      }
    });
    const write = (parent, d) => {
      const node = parent.append("text").attr("font-size", d.size);
      d.parts.forEach((p) => {
        const part = node.append("tspan").text(p.text).attr("fill", p.fill || t.ink);
        if (p.bold) part.attr("font-weight", 700);
        if (p.size) part.attr("font-size", p.size);
      });
      return node;
    };
    const measure = svg.append("g").attr("visibility", "hidden");
    texts.forEach((d) => {
      const node = write(measure, d).node();
      d.wide = node.getComputedTextLength ? node.getComputedTextLength()
        : d.parts.reduce((n, p) => n + p.text.length, 0) * d.size * 0.55;
    });
    measure.remove();
    const widest = (side) =>
      Math.max(0, ...texts.filter((d) => d.side === side).map((d) => d.wide));
    // Names get the room they need and the columns keep a floor, the
    // rule renderSankey settled: both ends give way by the same share.
    let leftRoom = widest("left") + 12;
    let rightRoom = widest("right") + 12;
    const spare = Math.max(60, width - Math.max(140, width * 0.42));
    if (leftRoom + rightRoom > spare) {
      const share = spare / (leftRoom + rightRoom);
      leftRoom = Math.floor(leftRoom * share);
      rightRoom = Math.floor(rightRoom * share);
    }
    const xa = leftRoom, xb = Math.max(xa + 60, width - rightRoom);
    const step = (xb - xa) / last;
    const X = (k) => xa + step * k;

    // The years. The first column is where things stood before the
    // first year shown and has no year to be called.
    const every = Math.max(1, Math.ceil(22 / step));
    const years = svg.append("g").attr("font-size", fs);
    labels.forEach((label, k) => {
      years.append("line")
        .attr("x1", X(k)).attr("x2", X(k))
        .attr("y1", fs + 8).attr("y2", height - 2)
        .attr("stroke", t.grid).attr("stroke-width", 1);
      if (!label || (last - k) % every) return;
      years.append("text")
        .attr("x", X(k)).attr("y", fs + 1)
        .attr("text-anchor", "middle").attr("fill", t.muted)
        .text(step >= 38 ? label : "\u2019" + String(label).slice(-2));
    });

    // One group per branch, so a branch is isolated whole. Solid fills
    // and no edge: a ribbon that changes hands takes the buyer's colour
    // from the bend, and the ribbons of one band touch.
    const ribbons = svg.append("g")
      .selectAll("g")
      .data(branches)
      .join("g")
        .attr("class", "dd-own-branch");
    const marks = [];
    ribbons.each(function (b) {
      const g = d3.select(this);
      const h = b.n * unit;
      // One path per run of a colour, not one per year: a seam at every
      // column would rule a band with lines that mean nothing.
      let run = null;
      const close = () => {
        if (!run) return;
        let d = `M${X(run.from)},${b.y[run.from]}`;
        for (let k = run.from; k < run.to; k++) {
          const mx = (X(k) + X(k + 1)) / 2;
          d += `C${mx},${b.y[k]} ${mx},${b.y[k + 1]} ${X(k + 1)},${b.y[k + 1]}`;
        }
        d += `L${X(run.to)},${b.y[run.to] + h}`;
        for (let k = run.to; k > run.from; k--) {
          const mx = (X(k) + X(k - 1)) / 2;
          d += `C${mx},${b.y[k] + h} ${mx},${b.y[k - 1] + h} ${X(k - 1)},${b.y[k - 1] + h}`;
        }
        // Edged in its own colour: two fills that only touch leave a
        // hairline of the page between them where the edge is smoothed.
        g.append("path").attr("d", d + "Z")
          .attr("fill", run.fill)
          .attr("stroke", run.fill).attr("stroke-width", 0.5);
        run = null;
      };
      for (let k = 0; k < last; k++) {
        const from = b.seq[k], to = b.seq[k + 1];
        if (from < 0 || to < 0) { close(); continue; }
        const left = from !== to && holders[to].kind === "exit";
        const fill = left ? stub : tone(to);
        if (run && run.fill !== fill) close();
        if (!run) run = { from: k, fill };
        run.to = k + 1;
        if (from !== to)
          marks.push({ branch: b, x: X(k + 1), y: b.y[k + 1] + h / 2,
                       fill: to === focus ? gold : dotGrey });
      }
      close();
    });
    // The lines inside a band, only near a branch (ownerSankeyDividers).
    // In the page's own colour, so they read as a cut in dark as in
    // light. A gradient per line, in the chart's own coordinates: the
    // line is horizontal, and a gradient measured against a box with no
    // height does not paint. Ids are minted per chart, since url(#id)
    // resolves across the whole page.
    const FADES = { in: [[0, 0], [1, 1]], out: [[0, 1], [1, 0]],
                    both: [[0, 1], [0.5, 0.25], [1, 1]] };
    const cuts = ownerSankeyDividers(graph, unit);
    const defs = svg.append("defs");
    cuts.forEach((d) => {
      d.id = uid("dd-own-cut");
      const fade = defs.append("linearGradient")
        .attr("id", d.id).attr("gradientUnits", "userSpaceOnUse")
        .attr("x1", X(d.k)).attr("x2", X(d.k + 1)).attr("y1", 0).attr("y2", 0);
      FADES[d.fade].forEach(([at, opacity]) => {
        fade.append("stop").attr("offset", at)
          .attr("stop-color", t.surface).attr("stop-opacity", opacity);
      });
    });
    svg.append("g")
      .attr("fill", "none").attr("stroke-width", 0.6)
      .attr("pointer-events", "none")
      .selectAll("path")
      .data(cuts)
      .join("path")
        .attr("d", (d) => {
          const x0 = X(d.k), x1 = X(d.k + 1), mx = (x0 + x1) / 2;
          return `M${x0},${d.y0}C${mx},${d.y0} ${mx},${d.y1} ${x1},${d.y1}`;
        })
        .attr("stroke", (d) => `url(#${d.id})`);

    // A dot where a newsroom changes hands, over every ribbon so none is
    // hidden under a later branch. It fades with its own branch.
    // It takes no pointer: the ribbon under it answers.
    svg.append("g")
      .attr("stroke", t.surface).attr("stroke-width", 1)
      .attr("pointer-events", "none")
      .selectAll("circle")
      .data(marks)
      .join("circle")
        .attr("class", "dd-own-branch")
        .attr("cx", (d) => d.x).attr("cy", (d) => d.y)
        .attr("r", Math.max(2, Math.min(3, unit * 0.7)))
        .attr("fill", (d) => d.fill);

    const names = svg.append("g")
      .selectAll("g")
      .data(texts)
      .join("g")
      .each(function (d) {
        const node = write(d3.select(this), d);
        const x = d.side === "left" ? xa - 6 : X(d.k) + (d.side === "right" ? 6 : 5);
        node.attr("x", x).attr("y", d.y).attr("dy", "0.35em")
          .attr("text-anchor", d.side === "left" ? "end" : "start");
        // Only where it does not fit: the name is cut to the room left
        // after any count before it, and stays whole in the tooltip.
        const room = d.side === "left" ? xa - 8 : width - x - 2;
        if (d.wide > room) {
          const tail = node.select("tspan:last-child").node();
          const said = tail.getComputedTextLength ? tail.getComputedTextLength() : d.wide;
          trimTo(tail, d.parts[d.parts.length - 1].text, room - (d.wide - said));
        }
      });

    // A band at a year: a strip over each column as tall as the holder's
    // band there, so the count has something to be pointed at. A ribbon
    // answers between the columns, a band on them.
    const stops = [];
    holders.forEach((holder, h) => {
      if (holder.kind === "exit") return;
      counts[h].forEach((n, k) => { if (n) stops.push({ h, k, n }); });
    });
    const grip = Math.max(4, Math.min(12, step * 0.22));
    const deep = (d) => Math.max(8, lay.reach[d.h][d.k][1] - lay.reach[d.h][d.k][0]);
    const bands = svg.append("g")
      .attr("fill", "transparent")
      .selectAll("rect")
      .data(stops)
      .join("rect")
        .attr("x", (d) => X(d.k) - grip)
        .attr("width", grip * 2)
        .attr("y", (d) => mid(d.h, d.k) - deep(d) / 2)
        .attr("height", deep);

    // The hover layer every other d3 kind carries. A ribbon isolates its
    // branch and says which newsrooms are in it and each change of hands
    // with its year; a band or a name isolates what that holder held.
    const tip = tooltip(el);
    const group = svg.selectAll(".dd-own-branch");
    const branchOf = (d) => d.branch || d;
    const yearAt = (k) => labels[k] || `end of ${periods[k]}`;
    const branchTip = (b) => {
      let html = tipHead(many(b.n));
      let moved = false;
      for (let k = 0; k < last; k++) {
        const from = b.seq[k], to = b.seq[k + 1];
        if (from === to || to < 0) continue;
        moved = true;
        html += tipRow(yearAt(k + 1), from < 0
          ? `Launched under ${holders[to].holder}`
          : `${holders[from].holder} \u2192 ${holders[to].holder}`);
      }
      if (!moved) {
        const only = b.seq.find((h) => h >= 0);
        html += tipRow("held by", holders[only].holder);
      }
      b.names.slice(0, 12).forEach((name, i) => {
        html += tipRow(i ? "" : (b.n === 1 ? noun : noun + "s"), name);
      });
      if (b.names.length > 12)
        html += tipRow("", `and ${b.names.length - 12} more`);
      return html;
    };
    interactive(ribbons, tip, branchTip,
      { group, related: (target, other) => branchOf(other) === target });
    interactive(bands, tip, (d) =>
      tipHead(holders[d.h].holder) + tipRow(yearAt(d.k), many(d.n)),
      { group, related: (target, other) => branchOf(other).seq[target.k] === target.h });
    interactive(names, tip, (d) =>
      tipHead(holders[d.h].holder) + tipRow(yearAt(d.k), many(counts[d.h][d.k])),
      { group, related: (target, other) => branchOf(other).seq.includes(target.h) });
    // What the dated columns could not place. Named, so a count that is
    // one short of the registry's says why.
    const out = ((data && data.meta) || {}).left_out || [];
    if (out.length) {
      const note = document.createElement("p");
      note.className = "dd-note";
      note.textContent =
        "Not drawn: " + out.join(", ") + ". The registry no longer lists " +
        (out.length === 1 ? "it" : "them") + " under " + holders[focus].holder +
        " and no dated event says when " + (out.length === 1 ? "it" : "they") + " left.";
      el.appendChild(note);
    }
  }

  // A sankey: how much flows from each of one thing to each of another.
  //
  // Two vocabularies, which is what separates it from the chord beneath.
  // A chord folds one vocabulary against itself and its ring makes both
  // ends the same set; a sankey has owners down the left and the
  // newsrooms they own down the right, and the same name on both sides
  // would be two different nodes.
  //
  // Colour follows the left column, the one the flows come from: that is
  // the thing the chart is comparing -- who owns how much of this -- and
  // there are few enough of them to tell apart. Colouring by the right
  // column instead gives a hue per newsroom, which past about nine is a
  // key nobody can read.
  function renderSankey(el, config, rows, t, width) {
    const d3 = global.d3;
    const { from, to, value } = config;
    if (!from || !to || !value) {
      el.textContent = "Pick the from, to, and value columns."; return;
    }
    if (typeof d3.sankey !== "function") {
      el.textContent = "The sankey layout did not load.";
      return;
    }
    rows = coerce(rows.slice(), value);
    const { nodes, links, lefts, sides, folded } = sankeyGraph(rows, from, to, value);
    if (!links.length) { el.textContent = "No flows to draw."; return; }

    // Never cycled. Past the palette a hue would be reused for a second
    // owner, and two owners in one colour is a chart that says they are
    // the same one. The tail takes the neutral instead and keeps its own
    // node and its own label, because a long tail of small owners is
    // most of what this chart is about -- folding them into one "Other"
    // would answer the question by deleting it.
    const hue = new Map(lefts.map((at, i) =>
      [at, i < t.series.length ? t.series[i] : t.other]));
    const greyed = Math.max(0, lefts.length - t.series.length);

    // Room for the longest label on each side, measured rather than
    // guessed: the names here are newsroom names and owner names, and
    // guessing clipped "Southeast Missourian" in half.
    // Room per node rather than per link: a node is what carries a
    // label, and a label is what has to be readable. Both sides are
    // capped, so this cannot run away.
    const rows_deep = Math.max(sides[0].size, sides[1].size);
    const height = Math.max(320, Math.min(26 * rows_deep + 40, 760));
    const svg = d3.create("svg")
      .attr("viewBox", [0, 0, width, height])
      .attr("width", width).attr("height", height)
      .attr("font-family", FONT)
      .attr("font-size", 12);
    // In the document before anything is measured. `getComputedTextLength`
    // returns 0 on a detached element, and a detached svg is what
    // `d3.create` makes -- so every measurement here was zero, the room
    // for labels came out as the 10px of padding, and 26 of them ran off
    // the edges of the ownership map while the trimming decided they all
    // fitted.
    el.replaceChildren(svg.node());
    const measure = svg.append("g").attr("visibility", "hidden");
    function widest(side) {
      let most = 0;
      for (const name of sides[side].keys()) {
        const node = measure.append("text").text(name).node();
        most = Math.max(most, node.getComputedTextLength
          ? node.getComputedTextLength() : name.length * 6.6);
      }
      return most;
    }

    // Names get the room they need, and the flows keep a floor.
    //
    // Each side used to be capped at 28% of the width whether or not
    // anything needed capping, so "The Kansas City Star" and "St. Louis
    // city, MO" were trimmed while the middle of the diagram had room to
    // spare. A cap that binds when nothing is short is not a cap, it is
    // the layout.
    //
    // Only where the two sides together would leave the flows less than
    // the floor do they give way, and then both by the same proportion:
    // trimming one side to spare the other would say the names on that
    // side matter less.
    let leftRoom = widest(0) + 10;
    let rightRoom = widest(1) + 10;
    measure.remove();

    // What the bands need to still read as bands. Below this the diagram
    // is two columns of text with a smear between them.
    const floor = Math.max(120, width * 0.3);
    const spare = Math.max(60, width - floor);
    if (leftRoom + rightRoom > spare) {
      const share = spare / (leftRoom + rightRoom);
      leftRoom = Math.floor(leftRoom * share);
      rightRoom = Math.floor(rightRoom * share);
    }

    const layout = d3.sankey()
      .nodeWidth(10)
      .nodePadding(Math.max(4, Math.min(14, 220 / Math.max(nodes.length, 1))))
      .extent([[leftRoom, 10], [Math.max(leftRoom + 60, width - rightRoom), height - 10]]);
    const graph = layout({
      nodes: nodes.map((n) => ({ ...n })),
      links: links.map((l) => ({ ...l })),
    });

    // Links under nodes, so a band never covers the block it arrives at.
    const bands = svg.append("g")
      .attr("fill", "none")
      .selectAll("path")
      .data(graph.links)
      .join("path")
        .attr("d", d3.sankeyLinkHorizontal())
        .attr("stroke", (d) => hue.get(d.source.index) || t.other)
        .attr("stroke-width", (d) => Math.max(1, d.width))
        .attr("stroke-opacity", 0.45);

    const blocks = svg.append("g")
      .selectAll("rect")
      .data(graph.nodes)
      .join("rect")
        .attr("x", (d) => d.x0)
        .attr("y", (d) => d.y0)
        .attr("width", (d) => d.x1 - d.x0)
        .attr("height", (d) => Math.max(1, d.y1 - d.y0))
        .attr("fill", (d) => d.side === 0 ? (hue.get(d.index) || t.other) : t.muted);

    // Outside the diagram on both sides, so a label never sits on a band.
    //
    // Trimmed to the room measured for it. The room is capped at a share
    // of the width -- a name may be longer than any sane column -- and
    // capping the room without shortening the text is what ran
    // "www.fourstateshomepage.com" 171 pixels off the right edge and cut
    // 26 labels on the ownership map. The whole name stays in the
    // tooltip, so nothing is lost by trimming it.
    const labels = svg.append("g")
      .attr("fill", t.ink)
      .selectAll("text")
      .data(graph.nodes)
      .join("text")
        .attr("x", (d) => d.side === 0 ? d.x0 - 6 : d.x1 + 6)
        .attr("y", (d) => (d.y0 + d.y1) / 2)
        .attr("dy", "0.35em")
        .attr("text-anchor", (d) => d.side === 0 ? "end" : "start")
        .each(function (d) {
          trimTo(this, d.name, (d.side === 0 ? leftRoom : rightRoom) - 8);
        });

    // The same hover layer every other d3 kind here carries. The sankey
    // was drawn last and had only the browser's own <title>: a tooltip
    // that waits a second, cannot be styled, and never appears at all on
    // a touch screen. It also could not do the thing this chart most
    // needs, which is to separate one flow from the eighty crossing it.
    //
    // A band isolates itself. A block isolates every band touching it,
    // which is how you read "everything this publisher covers" off a
    // diagram where its bands run under six others. Labels answer for
    // their own block, because the label is the part small enough to be
    // trimmed and so the part a reader points at to find out what it said.
    const tip = tooltip(el);
    const touching = (node, band) => band.source === node || band.target === node;
    const blockTip = (d) =>
      tipHead(d.name) +
      tipRow(d.side === 0 ? "flows out" : "flows in", d.value);

    interactive(bands, tip, (d) =>
      tipHead(`${d.source.name} \u2192 ${d.target.name}`) +
      tipRow(value, d.value),
      { group: bands, related: (target, other) => target === other });
    interactive(blocks, tip, blockTip,
      { group: bands, related: touching });
    interactive(labels, tip, blockTip,
      { group: bands, related: touching });

    // What was folded, and into what. A chart of the top twelve that
    // looks like a chart of everything is the one thing a cap must not
    // do quietly.
    if (folded && (folded.left || folded.right)) {
      const said = [];
      if (folded.left) said.push(folded.left + " on the left");
      if (folded.right) said.push(folded.right + " on the right");
      const note = document.createElement("p");
      note.className = "dd-note";
      note.textContent =
        said.join(" and ") + " are gathered into \u201c" + REST +
        "\u201d, which is drawn at its full size. Narrow the values on the " +
        "fields step to choose which are shown.";
      el.appendChild(note);
    }
    if (greyed) {
      const note = document.createElement("p");
      note.className = "dd-note";
      note.textContent =
        "The " + t.series.length + " largest are coloured; the other " +
        greyed + (greyed === 1 ? " is grey" : " are grey") +
        " and told apart by their labels.";
      el.appendChild(note);
    }
  }

  // The panel's own top: what the page put there on the left, the way
  // back on the right. One row rather than two stacked, because the way
  // back is a control and the takeaway is prose, and a control below
  // three lines of prose is one somebody has to hunt for.
  //
  // With neither, there is no top: an embed's table has no takeaway and no
  // way back, and an empty head still drew its padding and rule -- a blank
  // band and a stray line between the page's own figure title and the
  // table. An empty fragment puts nothing in its place.
  function panelHead(takeaway, back) {
    if (!takeaway && !back) return document.createDocumentFragment();
    const head = document.createElement("div");
    head.className = "dd-panel-head";
    const left = document.createElement("div");
    left.className = "dd-panel-lead";
    if (takeaway) left.appendChild(takeaway);
    head.appendChild(left);
    if (back) head.appendChild(back);
    return head;
  }

  // Put `text` in `node`, shortened with an ellipsis until it fits
  // `room`. Measured rather than counted: "www.stltoday.com" and
  // "Webster Groves" are the same number of characters and not the same
  // width, and a character budget cuts one of them early and the other
  // late.
  function trimTo(node, text, room) {
    node.textContent = text;
    if (!node.getComputedTextLength || room <= 0) return;
    if (node.getComputedTextLength() <= room) return;
    let lo = 0, hi = text.length;
    while (lo < hi) {
      const mid = Math.ceil((lo + hi) / 2);
      node.textContent = text.slice(0, mid) + "\u2026";
      if (node.getComputedTextLength() <= room) lo = mid; else hi = mid - 1;
    }
    node.textContent = lo > 0 ? text.slice(0, lo) + "\u2026" : "\u2026";
  }

  //: What a blank name is called. A newsroom with no owner recorded is
  //: not owned by nobody, and a node labelled "" says it is.
  const NOT_RECORDED = "Not recorded";

  // How many nodes a side can carry and still be read. A sankey of
  // cities against publishers is 111 against 179 -- a wall of labels in
  // 4pt type, which is not a chart of anything. Twelve a side is about
  // what fits at a readable size, and on that corpus the top twelve
  // cities are 69% of the articles.
  //
  // The rest are not dropped. Each side folds its tail into one node, so
  // the total still adds up and a reader can see how much is in it --
  // dropping them would silently redraw the question as "the top twelve"
  // while still looking like a chart of everything.
  const CAP_SIDE = 12;
  const REST = "Everything else";

  // The graph a sankey draws, without drawing it. Separated because this
  // is the part with decisions in it -- two vocabularies, summing, the
  // colour order, what is too much to draw -- and the drawing is d3
  // doing what d3 does.
  function sankeyGraph(rows, from, to, value, cap) {
    const room = cap === undefined ? CAP_SIDE : cap;
    // What each name is worth on its own side, before anything folds.
    const weigh = (key) => {
      const total = new Map();
      for (const r of rows) {
        const name = String(r[key] ?? "").trim() || NOT_RECORDED;
        total.set(name, (total.get(name) || 0) + (+r[value] || 0));
      }
      return total;
    };
    const keep = (key) => {
      const ranked = [...weigh(key)].sort((a, b) => b[1] - a[1]);
      return {
        names: new Set(ranked.slice(0, room).map(([name]) => name)),
        folded: Math.max(0, ranked.length - room),
      };
    };
    const left = keep(from), right = keep(to);
    const fold = (side, name) => {
      const clean = String(name ?? "").trim() || NOT_RECORDED;
      return side.names.has(clean) ? clean : REST;
    };
    if (left.folded || right.folded) {
      rows = rows.map((r) => ({
        ...r,
        [from]: fold(left, r[from]),
        [to]: fold(right, r[to]),
      }));
    }
    const graph = _sankeyGraph(rows, from, to, value);
    graph.folded = { left: left.folded, right: right.folded };
    return graph;
  }

  function _sankeyGraph(rows, from, to, value) {
    // One node per name per side. A name can appear on both, and an
    // owner that is also a newsroom is two nodes with a link between
    // them rather than one node with a loop.
    const sides = [new Map(), new Map()];
    const nodes = [];
    function nodeAt(side, name) {
      const key = String(name ?? "").trim() || NOT_RECORDED;
      if (!sides[side].has(key)) {
        sides[side].set(key, nodes.length);
        nodes.push({ name: key, side });
      }
      return sides[side].get(key);
    }

    // Summed, because a pivot hands back one row per pair and a file may
    // hand back several. Two rows for the same pair are one flow, not
    // two bands stacked at the same place.
    const flows = new Map();
    for (const r of rows) {
      const amount = +r[value] || 0;
      if (amount <= 0) continue;
      const a = nodeAt(0, r[from]), b = nodeAt(1, r[to]);
      const key = a + ":" + b;
      flows.set(key, (flows.get(key) || 0) + amount);
    }
    const links = [...flows].map(([key, amount]) => {
      const [a, b] = key.split(":").map(Number);
      return { source: a, target: b, value: amount };
    });

    // The left column, biggest first, is the colour order -- so the
    // largest gets the first hue and the ordering is a fact about the
    // data rather than about the order the rows arrived in.
    const weight = new Map();
    for (const link of links) {
      weight.set(link.source, (weight.get(link.source) || 0) + link.value);
    }
    const lefts = [...sides[0].values()].sort(
      (a, b) => (weight.get(b) || 0) - (weight.get(a) || 0));
    return { nodes, links, lefts, sides };
  }


  // A flow map: counties drawn, and an arc between the two each row
  // names.
  //
  // A chord shows that a system exists; only a map shows WHERE. The
  // finding these were built for is that Audrain commutes toward
  // Columbia and Osage toward Jefferson City -- two hubs, forty miles
  // apart -- which a ring of ribbons cannot express because it has no
  // geography in it.
  //
  // Rows carry the county each end IS (`from_geo`, `to_geo`) as well as
  // what it is called. Names alone cannot land an arc on a shape: eight
  // states have a Boone County.
  function renderFlowMap(el, config, rows, opts, t, width) {
    const d3 = global.d3;
    const from = config.from, to = config.to, value = config.value;
    const fromGeo = config.from_geo || "from_fips";
    const toGeo = config.to_geo || "to_fips";
    if (!from || !to || !value) {
      el.textContent = "Pick the from, to, and value columns."; return;
    }
    rows = coerce(rows.slice(), value).filter(
      (r) => r[fromGeo] && r[toGeo] && +r[value] > 0);
    if (!rows.length) {
      el.textContent = "No flows with a county at both ends."; return;
    }

    const ids = [];
    for (const r of rows) ids.push(String(r[fromGeo]), String(r[toGeo]));

    boundaries(opts.geoBase, "counties", ids, opts.geoUrls).then((features) => {
      const wanted = new Set(ids.map(String));
      const focus = String(config.focus || "").trim();
      const chosen = Array.isArray(config.frame) ? config.frame.map(String) : [];
      // By the feature itself, and when nothing is chosen, the counties
      // the flows name.
      let shown = framedBy(features, focus, chosen, (f) => String(f.id),
        (all) => all.filter((f) => wanted.has(String(f.id))));
      if (!shown.length) shown = features.filter((f) => wanted.has(String(f.id)));
      if (!shown.length) {
        const sample = String(rows[0][fromGeo] || "");
        el.textContent = /^\d{5}$/.test(sample)
          ? "Those county codes are not in the basemap."
          : `The county columns hold "${sample}", which is a name rather `
            + "than a five-digit county code. Point From county and To "
            + "county at columns of FIPS codes.";
        return;
      }

      // Height from the SHAPE. Counties in one corner of a state are
      // tall and narrow, and a fixed ratio left half the canvas empty
      // while squeezing the part with the data in it.
      const fitted = d3.geoAlbersUsa().fitWidth(
        width, { type: "FeatureCollection", features: shown });
      const bounds = d3.geoPath(fitted).bounds(
        { type: "FeatureCollection", features: shown });
      const height = Math.round(Math.min(
        Math.max(bounds[1][1] - bounds[0][1], width * 0.45), width * 1.4));
      // Inset: arcs bow outside the counties they join, and a projection
      // fitted to the counties alone clips them.
      const pad = Math.round(Math.min(width, height) * 0.09);
      const projection = d3.geoAlbersUsa().fitExtent(
        [[pad, pad], [width - pad, height - pad]],
        { type: "FeatureCollection", features: shown });
      const path = d3.geoPath(projection);
      // Centroid of the SHAPE, not the bounding box: a river county is a
      // crescent and its box centre can sit outside it.
      const at = new Map(shown.map((f) => [String(f.id), path.centroid(f)]));
      const shapeOf = new Map(shown.map((f) => [String(f.id), f]));

      const svg = svgRoot(width, height, t, { centred: false });

      const pin = new Set(String(config.highlight || "").split(",")
        .map((n) => n.trim()).filter(Boolean));
      const nameOf = new Map();
      for (const r of rows) {
        nameOf.set(String(r[fromGeo]), String(r[from]));
        nameOf.set(String(r[toGeo]), String(r[to]));
      }
      const isSubject = (geoid) => pin.has(nameOf.get(String(geoid)));

      // Subject counties read LIGHTER than the land around them. A
      // darker patch reads as a hole, and a pale ground is what the
      // lines need to show against. Borders stay one weight: a heavier
      // edge on three of seventeen counties reads as a property of those
      // borders rather than of the counties.
      svg.append("g").selectAll("path").data(shown).join("path")
        .attr("d", path)
        .attr("fill", (f) => (pin.size && isSubject(f.id)
          ? d3.interpolateLab(t.missing, t.surface)(0.55) : t.missing))
        .attr("stroke", t.boundary)
        .attr("stroke-width", 0.6);

      // Where a line crosses into a county, by bisection on "is this
      // point inside it" in geographic space. The border is a polygon
      // with hundreds of vertices and intersecting it directly buys
      // nothing here. Null when the target is not inside the county at
      // all -- a river county is a crescent and its centroid can fall
      // outside it.
      const crossInto = (fromPt, toPt, geoid) => {
        const shape = shapeOf.get(geoid);
        if (!shape || !projection.invert) return null;
        const at01 = (u) => [
          fromPt[0] + (toPt[0] - fromPt[0]) * u,
          fromPt[1] + (toPt[1] - fromPt[1]) * u,
        ];
        const inside = (u) => {
          const ll = projection.invert(at01(u));
          return !!ll && d3.geoContains(shape, ll);
        };
        if (!inside(1)) return null;
        let out = 0, inn = 1;
        for (let i = 0; i < 18; i += 1) {
          const mid = (out + inn) / 2;
          if (inside(mid)) inn = mid; else out = mid;
        }
        return at01(inn);
      };
      const along = (a, b, u) => [
        a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u];

      const DEEP = 0.68, SHALLOW = 0.3;

      // Share, not raw workers. Boone sends 3,458 to Cole and Osage
      // 2,548 -- similar lines -- but that is 4% of Boone's
      // out-commuters against 44% of Osage's. The denominator is the
      // county's OWN traffic in that direction, taken at whichever end
      // is the subject.
      const outOf = new Map(), intoOf = new Map();
      for (const r of rows) {
        const a = String(r[fromGeo]), b = String(r[toGeo]);
        const n = +r[value] || 0;
        outOf.set(a, (outOf.get(a) || 0) + n);
        intoOf.set(b, (intoOf.get(b) || 0) + n);
      }

      const legs = [];
      for (const r of rows) {
        const a = String(r[fromGeo]), b = String(r[toGeo]);
        if (!at.has(a) || !at.has(b)) continue;
        const n = +r[value] || 0;
        const base = isSubject(a) ? outOf.get(a) : intoOf.get(b);
        legs.push({
          a, b, n,
          aName: String(r[from]), bName: String(r[to]),
          share: base ? n / base : 0,
        });
      }

      const pairs = new Map();
      for (const leg of legs) {
        const key = leg.a < leg.b ? `${leg.a}|${leg.b}` : `${leg.b}|${leg.a}`;
        const seen = pairs.get(key) || { legs: [] };
        seen.legs.push(leg);
        pairs.set(key, seen);
      }

      const drawn = [];
      [...pairs.entries()].forEach(([key, pair]) => {
        pair.legs.sort((x, y) => y.n - x.n);
        const lead = pair.legs[0];
        pair.legs.forEach((leg, rank) => {
          drawn.push(Object.assign({}, leg, {
            rank, pairShare: lead.share, key,
          }));
        });
      });

      // Only what touches the subject, and only what is a real part of
      // its traffic: 3% of a county's commuters. It is a share, so it
      // means the same for Boone and for Osage.
      const FLOOR = 0.03;
      const kept = (pin.size
        ? drawn.filter((r) => isSubject(r.a) || isSubject(r.b))
        : drawn).filter((r) => r.share >= FLOOR);

      // A CEILING ON ARROWS PER COUNTY.
      //
      // The floor is a share, so it means the same thing for a small
      // county as a large one -- but it says nothing about how many
      // arrows end up in one place. A hub county can clear it twenty
      // times over, and past a certain count no amount of routing saves
      // the picture: the arcs have nowhere left to go, the search runs
      // out of legal arrangements and falls back, and bases start
      // landing in counties the flow has nothing to do with.
      //
      // So each county admits a fixed number of pairs, largest first. A
      // pair is taken only if BOTH its counties still have room, which
      // bounds the arrows at every county on the map and not just at
      // the highlighted ones. A hub then spends its own budget on its
      // largest flows and the rest are left out, which is the trade the
      // cap exists to make.
      const CAP = +config.max_arrows > 0 ? +config.max_arrows : 6;
      const room = new Map();
      const taken = new Set();
      const ranked = [...new Set(kept.map((r) => r.key))]
        .map((key) => kept.find((r) => r.key === key))
        .sort((m, n) => n.pairShare - m.pairShare);
      for (const pair of ranked) {
        const left = room.get(pair.a) || 0, right = room.get(pair.b) || 0;
        if (left >= CAP || right >= CAP) continue;
        taken.add(pair.key);
        room.set(pair.a, left + 1);
        room.set(pair.b, right + 1);
      }
      const shownArcs = kept.filter((r) => taken.has(r.key));
      if (!shownArcs.length) {
        el.replaceChildren(svg.node());
        return;
      }

      // Line weight scales with the canvas AND with the counties.
      //
      // `max(20, width / 36)` floored the widest line at 20px however
      // small the map, so a 375px phone drew the same weight as a 720px
      // page and the biggest arcs swamped the counties they belong to.
      // Canvas width alone is not enough either: framing on a whole
      // state puts 115 counties in the same box, and a line sized for
      // seventeen buries them.
      //
      // So the cap is whichever is smaller -- a share of the canvas, or
      // a share of a typical county drawn on it. The floor stays
      // absolute, because below about a pixel a line is not drawn so
      // much as implied. Arrowheads are measured in stroke widths, so
      // they follow without a rule of their own.
      const spans = shown.map((f) => {
        const box = path.bounds(f);
        return Math.min(box[1][0] - box[0][0], box[1][1] - box[0][1]);
      });
      const typical = d3.median(spans) || width / 10;
      const fat = Math.max(3, Math.min(width / 36, typical * 0.4));
      // WHAT WIDTH MEANS, and it is a real choice -- but it is the ONLY
      // thing this setting changes. `share` goes on deciding which arcs
      // clear the 3% floor and which six a county keeps, because those
      // are questions about a county's own traffic and the answers
      // should not move when the drawing does. Making `share` itself a
      // headcount broke both: every count is above 0.03, so the floor
      // stopped filtering and the map filled with arrows.
      //
      // WIDTH IS THE COMMUTER COUNT, and there is no switch. One meaning
      // everywhere, nothing inverts, and the big county dominates --
      // true rather than tidy.
      //
      // The alternative, and what shipped first, was a share of the
      // subject county's OWN traffic. Within a single county that is
      // exactly right; across counties of different sizes it inverts,
      // because 90% of a very small county's outflow outdraws 50% of a
      // very large one's. On the Audrain/Boone/Osage map 13% of arrow
      // pairs had the WIDER arrow carrying FEWER people, worst case
      // 10.6x -- `Miller -> Osage` at 173 people drew wider than
      // `Randolph -> Boone` at 1,841. Under a headcount, none do.
      //
      // Dividing every flow by one shared denominator is not offered
      // either: the scale below normalises to the largest value, so a
      // shared constant cancels and draws exactly this picture.
      //
      // `share` still means what it always meant -- a share of the
      // county's own traffic -- and still drives the 3% floor, the
      // fan-out order and the tooltip. It simply no longer sets width.
      // Making `share` ITSELF a headcount, rather than separating the
      // two, broke the floor: every count is above 0.03, so nothing
      // filtered and the map filled with arrows.
      const widthOf = (r) => r.n;
      // SQUARE ROOT WHEN WIDTH IS A HEADCOUNT. Commuting counts are
      // heavily skewed -- the Boone corridor carries several times what
      // a rural pair does -- and on a linear scale the top flows sit at
      // the cap and overpower the map: everything else reads as absent
      // rather than as smaller.
      //
      // The root compresses the top without reordering anything, which
      // is the whole point: a wider arrow still means more people, it
      // just stops meaning "and nothing else matters".
      const w = d3.scaleSqrt()
        .domain([0, d3.max(shownArcs, widthOf) || 1])
        .range([Math.max(1.2, fat / 8), fat * 0.58]);

      // Where INSIDE the destination each leg aims. Five flows into
      // Boone all aimed at its centroid is the Boone collision: five
      // heads on one point. They fan across the county instead, spread
      // at right angles to the way each one arrives, so each has its
      // own place to land.
      const slots = new Map();
      for (const r of shownArcs.slice().sort((x, y) => y.share - x.share)) {
        const seen = slots.get(r.b) || [];
        seen.push(r);
        slots.set(r.b, seen);
      }
      const spread = new Map();
      for (const [geoid, group] of slots) {
        const box = path.bounds(shapeOf.get(geoid));
        const reach = Math.min(box[1][0] - box[0][0], box[1][1] - box[0][1]);
        // BY WIDTH, NOT BY INDEX. This gave every arrival the same slot
        // -- `(i - mid) * reach * 0.3` -- which holds only while the
        // arrows are about the same width. They are, when width is a
        // share of a county's own traffic: everything is a percentage
        // and the spread is narrow. When width is a headcount the top
        // flows are several times the rest, a wide arrow overruns a slot
        // sized for an average one, and the heads collide on the way in.
        //
        // Each leg now takes a band as wide as it is drawn, plus a small
        // gap, and the bands are laid end to end about the centre. Two
        // arrivals cannot overlap because neither is given room the
        // other is using.
        const widths = group.map((r) => w(widthOf(r)));
        const gap = Math.max(2, reach * 0.06);
        const need = widths.reduce((a, b) => a + b, 0) + gap * (group.length - 1);
        // A county only has so much edge. Where the bands do not fit,
        // every one is squeezed by the same factor, so the order and the
        // relative spacing survive and the fan stays inside the shape.
        const squeeze = need > reach ? reach / need : 1;
        let cursor = (-need * squeeze) / 2;
        group.forEach((r, i) => {
          const band = widths[i] * squeeze;
          spread.set(r, {
            step: cursor + band / 2,
            crowd: group.length,
          });
          cursor += band + gap * squeeze;
        });
      }

      // One hue for the whole map. Three put three meanings on colour at
      // once, and which county an arc belongs to is already given by
      // where it starts.
      //
      // COLOUR CARRIES DIRECTION, not size within a pair. It used to be
      // `rank === 0`, the larger leg of its own pair -- which is a
      // comparison a reader cannot make across the map, because a dark
      // arrow in one pair may be smaller than a light arrow in another.
      // Nothing about the shading was readable as a signal.
      //
      // Now it says which way the traffic runs relative to the counties
      // under study, which is the question the map exists to answer:
      //
      //   leaving a highlighted county   dark
      //   arriving at one                light
      //
      // Between TWO highlighted counties neither of those applies --
      // both are subjects -- so the pair rule stands there and the
      // larger leg is the darker, which is the one case where comparing
      // two arcs by shade is meaningful.
      const HUE = t.series[2 % t.series.length];
      const shadeBig = d3.interpolateLab(HUE, t.ink)(0.2);
      const shadeSmall = d3.interpolateLab(HUE, t.surface)(0.42);
      const colourOf = (r) => {
        const leaving = isSubject(r.a);
        const arriving = isSubject(r.b);
        if (leaving && !arriving) return shadeBig;
        if (arriving && !leaving) return shadeSmall;
        return r.rank === 0 ? shadeBig : shadeSmall;
      };
      const INK = 0.95, INK_SMALL = 1;
      const inkFor = (r) => (r.rank === 0 ? INK : INK_SMALL);

      // BOTH legs of a pair lie on ONE circle.
      //
      // Each leg used to take its radius from its own half of the route,
      // so the two halves met at the border with a kink in them. The
      // radius comes from the whole span now and both legs share it, so
      // a pair reads as a single smooth arc that happens to change
      // colour and thickness where the counties meet.
      // Arrowhead size, in stroke widths: a head is always in
      // proportion to its own line. The geometry needs this before it
      // can leave room for it.
      const HEAD = 2.4, HEAD_W = 3.4;
      // THE SHORTEST SHAFT THAT STILL READS AS AN ARROW, in multiples of
      // the arrow's own width. A flat 2.5 was hardcoded in the four
      // places that measure a leg -- the landing, the collision trace,
      // the legality check and the drawn path -- which made the minimum
      // length of any arrow 4.9 times its width, head included. For the
      // widest arrows that floor was what set their length: Callaway's
      // into Boone ran most of the way across the county because it was
      // fat, not because it had far to go. A wide arrow's head is
      // already unmistakable and needs almost no shaft behind it; a
      // hairline one needs the length to read at all.
      const leanOf = (wide) => Math.max(
        0.8, 2.6 - (fat ? Math.min(1, wide / fat) : 0) * 2.2);

      // A point inside `geoid` offset sideways from its centre, or the
      // centre when that lands outside the county -- a crescent county
      // can be stepped straight out of.
      const aimAt = (fromPt, geoid, step) => {
        const centre = at.get(geoid);
        if (!step || !projection.invert) return centre;
        const dx = centre[0] - fromPt[0], dy = centre[1] - fromPt[1];
        const len = Math.hypot(dx, dy) || 1;
        const tryAt = [centre[0] - (dy / len) * step,
          centre[1] + (dx / len) * step];
        const ll = projection.invert(tryAt);
        return (ll && d3.geoContains(shapeOf.get(geoid), ll)) ? tryAt : centre;
      };

      // How deep into its destination a leg reaches.
      //
      // `refX` 0 seats the arrowhead's BASE at the line's end, so the
      // head reaches HEAD stroke-widths further -- 48px on the widest
      // line here, enough to carry a point over the county's far border.
      // The line stops a head short of where the flow lands, so the
      // depth has to open far enough that what is left is a readable
      // line and not head alone.
      const landingOf = (r) => {
        const cA = at.get(r.a), cB = at.get(r.b);
        const lay = spread.get(r) || { step: 0, crowd: 1 };
        const aim = aimAt(cA, r.b, lay.step);
        const enter = crossInto(cA, aim, r.b) || cB;
        const reach = Math.hypot(aim[0] - enter[0], aim[1] - enter[1]) || 1;
        // Each later arrival into the same county stops shorter than the
        // one before, so flows end at their own depths rather than
        // piling five heads onto one centroid.
        const back = 1 - Math.min(lay.crowd - 1, 4) * 0.06;
        const wide = w(widthOf(r));
        // AS SHORT AS PRACTICAL TO BE CLEARLY DIRECTIONAL, and it does
        // not need to reach the centroid. `want` is the shortest arrow
        // that still reads as one -- a head plus a little shaft -- and
        // it was the FLOOR under a fixed 68%-of-the-way-in depth, so
        // every arrow drove most of the way to the centre whatever its
        // width. It is now the target and the old depth is the cap.
        //
        // The shaft a head needs shrinks as the arrow fattens: a wide
        // arrow is unmistakably directional on a stub, a hairline one
        // needs length to read at all. So the widest arrows -- which
        // are the ones that overlap most, and the ones that overpower
        // a county when they cross it -- become the shortest.
        const rel = fat ? Math.min(1, wide / fat) : 0;
        const want = HEAD * wide + wide * leanOf(wide);
        // The cap shrinks with width too. For the fattest arrows `want`
        // is longer than the run to the centroid, so the cap is what
        // binds and they drove 68% of the way in regardless -- which is
        // exactly the arrow that least needs the distance and most
        // overpowers the county it crosses.
        const cap = (r.rank === 0 ? DEEP : SHALLOW) * back * (1 - rel * 0.45);
        const depth = Math.min(0.95, cap, Math.max(want / reach, 0.12));
        return along(enter, aim, depth);
      };

      // ONE CIRCLE PER PAIR.
      //
      // Equal radii are not the same arc: two arcs of the same radius
      // leaving one point in different directions have different
      // centres, and the pair kinks where they meet. So the pair is one
      // circle, built THROUGH the base and tangent to the line between
      // the two counties, and the legs are the two halves of it -- same
      // centre, same radius, read as one arc that changes colour and
      // thickness at the county line.
      //
      // WHAT IS PINNED AND WHAT IS FREE. The base is pinned: it sits on
      // the border of the county the pair is about, and both legs leave
      // from it. Free are which way the arc bows and how hard, where
      // along that border the base sits, and how far each leg runs.
      // Pairs are placed heaviest first and each takes the least bent,
      // least shifted, least shortened arrangement that clears what is
      // already down -- so the big flows keep the straight routes and
      // the small ones go around them.
      // More places to try. Each is a pair's base sliding along the line
      // between its two counties; with only five, a crowded county ran
      // out of room and later pairs had to overlap. The tie-breaker
      // below still prefers the unshifted arrangement, so this only
      // matters where something is in the way.
      const SLIDE = [0, -0.4, 0.4, -0.8, 0.8, -1.2, 1.2];
      // Radius as a multiple of the distance between the two counties,
      // flattest first. The tight end is what lets a pair whose
      // counties do not touch bend around a third county instead of
      // going through it -- at 2.8 the arc only leaves the straight
      // line by about a twenty-second of its length, nowhere near
      // enough to route Audrain's line to Cole through Callaway.
      const CURVE = [9, 6, 4, 2.8, 2, 1.4, 1];
      const SIDE = [1, -1];
      // How far along its circle a leg runs before its head. SHORTENING
      // IS THE CHEAPEST WAY OUT OF A COLLISION -- an arrow that stops
      // earlier still starts in the right county, still points the right
      // way and still carries its width, so nothing it says is lost --
      // and it was both the least available option (34% at most) and the
      // most penalised one (`ri * 22`, the heaviest tie-breaker), so the
      // search would rather bend a pair into another arrow than let it
      // end sooner. Three arrivals into Boone sat on top of each other
      // for want of stopping short.
      const RUN = [1, 0.82, 0.66, 0.52, 0.4];
      const STEPS = 14;

      // The base, and the direction the pair runs, for a given shift
      // along the border. Shifting both centroids the same way sideways
      // slides the crossing along the border without turning the pair.
      const baseFor = (x, y, slide) => {
        const cX = at.get(x), cY = at.get(y);
        const span = Math.hypot(cY[0] - cX[0], cY[1] - cX[1]) || 1;
        const ux = (cY[0] - cX[0]) / span, uy = (cY[1] - cX[1]) / span;
        const off = slide * span * 0.16;
        const shift = (c) => [c[0] - uy * off, c[1] + ux * off];
        const aX = shift(cX), aY = shift(cY);
        const faceX = crossInto(aY, aX, x) || crossInto(cY, cX, x) || cX;
        const faceY = crossInto(aX, aY, y) || crossInto(cX, cY, y) || cY;
        const both = isSubject(x) && isSubject(y);
        const own = !both && isSubject(y) ? y : x;
        const meet = (both || !isSubject(own))
          ? [(faceX[0] + faceY[0]) / 2, (faceX[1] + faceY[1]) / 2]
          : (own === x ? faceX : faceY);
        return { meet, ux, uy, span };
      };

      const circleFor = (key, legs, slide, curve, side, run) => {
        const [x, y] = key.split("|");
        const { meet, ux, uy, span } = baseFor(x, y, slide);
        const rad = span * curve;
        // Centre one radius off the base, square to the way the pair
        // runs, so the circle passes through the base and leaves it
        // headed at the other county. `side` picks which way it bows.
        const cx = meet[0] + uy * rad * side;
        const cy = meet[1] - ux * rad * side;
        const reach = new Map();
        for (const leg of legs) {
          const land = landingOf(leg);
          reach.set(leg.b, run
            * Math.hypot(land[0] - meet[0], land[1] - meet[1]));
        }
        return {
          cx, cy, rad, y, reach, side,
          base: Math.atan2(meet[1] - cy, meet[0] - cx),
        };
      };

      // Points down the middle of every leg, arrowheads included, at the
      // width they are drawn -- enough to tell whether two pairs are on
      // top of one another.
      const traceOf = (c, legs) => {
        const out = [];
        const runs = [];
        for (const leg of legs) {
          const line = [];
          out.line = line;
          runs.push(line);
          const wide = w(widthOf(leg));
          const turn = (leg.b === c.y ? -1 : 1) * c.side;
          const far = Math.max((c.reach.get(leg.b) || 0) - HEAD * wide,
            wide * leanOf(wide)) + HEAD * wide;
          for (let i = 0; i <= STEPS; i += 1) {
            const angle = c.base + turn * ((far * (i / STEPS)) / c.rad);
            const at01 = {
              x: c.cx + c.rad * Math.cos(angle),
              y: c.cy + c.rad * Math.sin(angle),
              // The head is wider than its line, so it needs more room.
              wide: i > STEPS - 3 ? wide * HEAD_W : wide,
            };
            out.push(at01);
            runs[runs.length - 1].push(at01);
          }
        }
        return { points: out, runs };
      };

      // Proximity alone misses a crossing: on a long leg the samples sit
      // 25px apart and one line can pass clean between two of another's
      // points, which is how Audrain's line to Cole came to run straight
      // through the middle of Boone's. Segments are tested for a real
      // intersection as well, so a crossing is caught however coarsely
      // the two lines happen to be sampled.
      const turns = (a, b, c0) => Math.sign(
        (b.x - a.x) * (c0.y - a.y) - (b.y - a.y) * (c0.x - a.x));
      const crosses = (a, b, c0, d) => (
        turns(a, b, c0) !== turns(a, b, d)
        && turns(c0, d, a) !== turns(c0, d, b));

      // Two things the search may never trade away for a clear route:
      // the base stays on a border of one of the pair's own counties,
      // and every arrowhead's point lands inside the county the flow is
      // going to. A candidate that breaks either is not a candidate.
      const inside = (pt, geoid) => {
        if (!projection.invert) return true;
        const ll = projection.invert(pt);
        return !!ll && d3.geoContains(shapeOf.get(geoid), ll);
      };
      const legal = (c, legs, x, y) => {
        const seat = [c.cx + c.rad * Math.cos(c.base),
          c.cy + c.rad * Math.sin(c.base)];
        if (!inside(seat, x) && !inside(seat, y)) return false;
        for (const leg of legs) {
          const wide = w(widthOf(leg));
          const turn = (leg.b === c.y ? -1 : 1) * c.side;
          const far = Math.max((c.reach.get(leg.b) || 0) - HEAD * wide,
            wide * leanOf(wide)) + HEAD * wide;
          const angle = c.base + turn * (far / c.rad);
          if (!inside([c.cx + c.rad * Math.cos(angle),
            c.cy + c.rad * Math.sin(angle)], leg.b)) return false;
        }
        return true;
      };

      // A pair whose counties do not touch has to cross something on
      // the way. It should cross the quiet ground, not one of the
      // highlighted counties, which are where every other arrow is:
      // Audrain's line to Cole has Callaway and Boone to choose from
      // and belongs in Callaway.
      // Each trace point is inverted once, not once per county, and a
      // county is asked only when its bounds hold the point: the search
      // runs this SLIDE x CURVE x SIDE x RUN times per pair.
      const subjects = [...shapeOf.keys()].filter(isSubject);
      const boundsOf = new Map(subjects.map(
        (geoid) => [geoid, d3.geoBounds(shapeOf.get(geoid))]));
      const within = ([[x0, y0], [x1, y1]], [lon, lat]) =>
        lon >= x0 && lon <= x1 && lat >= y0 && lat <= y1;
      const trespass = (trace, x, y) => {
        if (!pin.size || !projection.invert) return 0;
        const lls = trace.points
          .map((p) => projection.invert([p.x, p.y])).filter(Boolean);
        let cost = 0;
        for (const geoid of subjects) {
          if (geoid === x || geoid === y) continue;
          const shape = shapeOf.get(geoid);
          const bounds = boundsOf.get(geoid);
          for (const ll of lls) {
            if (within(bounds, ll) && d3.geoContains(shape, ll)) cost += 60;
          }
        }
        return cost;
      };

      // HOW FAR APART ARRIVALS INTO ONE COUNTY SHOULD CROSS ITS BORDER.
      // Scaled to the county, because a big county has a long border to
      // spread across and a small one does not. Roughly a third of the
      // shape's diagonal: enough that two arrivals read as entering
      // through different stretches, not so much that a county with
      // four of them cannot satisfy it.
      const apart = new Map();
      {
        const path = d3.geoPath(projection);
        for (const [geoid, shape] of shapeOf) {
          const box = path.bounds(shape);
          apart.set(geoid, Math.hypot(box[1][0] - box[0][0],
            box[1][1] - box[0][1]) * 0.32);
        }
      }

      // Where each leg crosses into the county it is going to.
      const doorsOf = (c, legs) => {
        const out = [];
        legs.forEach((leg, i) => {
          const line = c.runs[i];
          for (let k = 0; k < line.length; k += 1) {
            if (inside([line[k].x, line[k].y], leg.b)) {
              out.push({ geoid: leg.b, x: line[k].x, y: line[k].y });
              return;
            }
          }
        });
        return out;
      };

      // THE FAN SPREADS WHERE ARROWS STOP; THIS SPREADS WHERE THEY ARRIVE.
      // Landing points are fanned around the destination's centroid, so
      // two arrivals can end well apart and still have entered the county
      // through the same few pixels of border and lain on each other the
      // whole way in -- which is what Randolph's and Audrain's arrows into
      // Boone were doing. Osage reads clearly because its arrivals happen
      // to come in through different stretches of its border; costing the
      // distance between crossings is what makes that general rather than
      // lucky.
      //
      // Semi-equal, not equal. It is a cost, so the exterior border
      // (`legal`), the arrows already placed and the trespass rule can all
      // still override it -- a county whose only clear approach is one
      // stretch of border keeps that approach.
      const bunched = (doors, already) => {
        let cost = 0;
        for (const d of doors) {
          const want = apart.get(d.geoid) || 0;
          if (!want) continue;
          for (const e of already) {
            if (e.geoid !== d.geoid) continue;
            const gap = Math.hypot(d.x - e.x, d.y - e.y);
            // Normalised, so it is worth about one crossing when two
            // arrows enter through the same point and nothing at all
            // once they are a third of the county apart.
            if (gap < want) cost += (((want - gap) / want) ** 2) * 400;
          }
        }
        return cost;
      };

      const clash = (trace, placed, laid) => {
        let cost = 0;
        for (const p of trace.points) {
          for (const q of placed) {
            const need = (p.wide + q.wide) / 2 + 3;
            const gap = Math.hypot(p.x - q.x, p.y - q.y);
            // NORMALISED BY THE ROOM THE PAIR NEEDED, not measured in
            // raw pixels. `(need - gap) ** 2` is in units of width
            // squared, so the fattest arrows -- exactly the ones the
            // people-width scale makes fattest -- scored their overlaps
            // in the thousands while everything else in the cost
            // function was worth tens. Length, arc and border spacing
            // were all being computed correctly and then drowned: the
            // search was not ignoring them, it could not hear them.
            // A full overlap is now worth about one crossing whatever
            // the arrow's width.
            if (gap < need) cost += (((need - gap) / need) ** 2) * 60;
          }
        }
        for (const mine of trace.runs) {
          for (const theirs of laid) {
            for (let i = 1; i < mine.length; i += 1) {
              for (let j = 1; j < theirs.length; j += 1) {
                if (crosses(mine[i - 1], mine[i], theirs[j - 1], theirs[j])) {
                  cost += 400;
                }
              }
            }
          }
        }
        return cost;
      };

      const circles = new Map();
      const byPair = new Map();
      for (const r of shownArcs) {
        byPair.set(r.key, (byPair.get(r.key) || []).concat([r]));
      }
      const placed = [], laid = [], doorway = [];
      // WIDEST FIRST, because the search is greedy: each pair is placed
      // against everything already down, and nothing moves once placed.
      // Whoever goes first gets the room. Ordering by `share` gave first
      // pick to the largest share of its own county's traffic, which
      // under a headcount width can be a thin arrow -- so the widest
      // arrows were placed last, into whatever space was left, and they
      // are the ones that cannot fit in a gap.
      const heaviest = [...byPair.entries()].sort(
        (m, n) => w(widthOf(n[1][0])) - w(widthOf(m[1][0])));
      for (const [key, legs] of heaviest) {
        const [x, y] = key.split("|");
        let best = null;
        SLIDE.forEach((slide, si) => {
          CURVE.forEach((curve, ci) => {
            for (const side of SIDE) {
              RUN.forEach((run, ri) => {
                const c = circleFor(key, legs, slide, curve, side, run);
                if (!legal(c, legs, x, y)) return;
                const trace = traceOf(c, legs);
                // Collisions dominate; the rest are tie-breakers that
                // keep the straightest, longest, unshifted arrangement
                // when nothing is in the way.
                // Shortening now costs about what sliding does, rather
                // than twice as much: it is a tie-breaker, so a clear
                // map still draws full-length arrows, but a crowded one
                // reaches for the shorter arrow before the contorted
                // one.
                const doors = doorsOf(trace, legs);
                const cost = clash(trace, placed, laid)
                  + trespass(trace, x, y)
                  + bunched(doors, doorway)
                  // SHORT AND STRAIGHT BEATS LONG AND BENT. Shortening
                  // was the dearest escape from a collision and bending
                  // among the cheapest, so the search bought its way out
                  // of every crowded county with the tightest arc on
                  // offer -- Cooper, Audrain and Osage->Cole all came
                  // back at the extreme end of CURVE while barely
                  // shortening at all. An arrow that stops earlier still
                  // says everything it has to say; one bent into a hook
                  // reads as a different kind of flow. Curving is now the
                  // dearest of the three and shortening the cheapest.
                  + si * 14 + ci * 26 + ri * 5 + (side < 0 ? 6 : 0);
                if (!best || cost < best.cost) best = { c, trace, cost, doors };
              });
            }
          });
        });
        if (!best) {
          const c = circleFor(key, legs, 0, CURVE[1], 1, 1);
          const trace = traceOf(c, legs);
          best = { c, trace, doors: doorsOf(trace, legs) };
        }
        circles.set(key, best.c);
        for (const p of best.trace.points) placed.push(p);
        for (const line of best.trace.runs) laid.push(line);
        for (const d of best.doors) doorway.push(d);
      }

      const routeOf = (r, wide) => {
        const c = circles.get(r.key);
        if (!c) return "M0,0";
        // Going toward Y runs one way round the circle; the other leg
        // is the same circle travelled the other way.
        const turn = (r.b === c.y ? -1 : 1) * c.side;
        const head = HEAD * wide;
        const run = Math.max((c.reach.get(r.b) || 0) - head,
          wide * leanOf(wide));
        const stop = c.base + turn * (run / c.rad);
        const from = [c.cx + c.rad * Math.cos(c.base),
          c.cy + c.rad * Math.sin(c.base)];
        const till = [c.cx + c.rad * Math.cos(stop),
          c.cy + c.rad * Math.sin(stop)];
        return `M${from[0]},${from[1]}A${c.rad},${c.rad} 0 0,`
          + `${turn > 0 ? 1 : 0} ${till[0]},${till[1]}`;
      };

      // One arrow per colour, scaled by the line it caps: `markerUnits`
      // defaults to stroke widths, so a head is always in proportion to
      // its own line. `overflow` visible because a marker clips to its
      // viewBox and the tip sits on the edge -- without it every point
      // comes out flattened.
      const defs = svg.append("defs");
      // UNIQUE PER MOUNT, not per canvas width. The id was
      // `dd-ar-<n>-<hash of width>`, and `arrowIds` starts empty on
      // every render -- so two flow maps of the same width on one page
      // both minted `dd-ar-0-<same hash>`. SVG resolves `marker-end` by
      // id across the whole document, so the second chart's markers
      // captured the first's arrowheads and half the heads came out the
      // wrong colour. Seen side by side while choosing what width should
      // mean; it would happen to any page carrying two of these.
      const arrowIds = new Map();
      const mint = (arrowSeq += 1);
      const arrowFor = (colour) => {
        if (!arrowIds.has(colour)) {
          const id = `dd-ar-${mint}-${arrowIds.size}`;
          arrowIds.set(colour, id);
          defs.append("marker")
            .attr("id", id).attr("viewBox", "0 0 10 10")
            .attr("refX", 0).attr("refY", 5)
            .attr("markerWidth", HEAD).attr("markerHeight", HEAD_W)
            .attr("overflow", "visible").attr("orient", "auto")
            .append("path").attr("d", "M0,2 L10,5 L0,8 Z")
            .attr("fill", colour);
        }
        return arrowIds.get(colour);
      };
      const haloArrow = arrowFor(t.boundary);

      // WITHIN a pair the smaller leg draws last, so it sits on its
      // partner. ACROSS pairs the larger wins, so a small flow crossing
      // a big one passes underneath. Sorting by the pair's weight first
      // and by rank second satisfies both.
      const ordered = shownArcs.slice().sort(
        (x, y) => (x.pairShare - y.pairShare) || (x.rank - y.rank));
      // The lighter leg gets a hairline behind it -- a slightly wider
      // line and a slightly larger arrowhead in the boundary colour.
      // SVG cannot outline a stroke, and a stroked arrowhead draws its
      // edge inside the fill as well as outside, which read as a diamond
      // sitting in the middle of the head.
      const layers = [];
      for (const r of ordered) {
        if (r.rank > 0) layers.push({ r, halo: true });
        layers.push({ r, halo: false });
      }

      const all = svg.append("g").attr("fill", "none")
        .selectAll("path").data(layers).join("path")
        .attr("d", (d) => routeOf(d.r, w(widthOf(d.r)) + (d.halo ? 1.2 : 0)))
        // Butt, not round: a round cap pokes out from under the head.
        .attr("stroke-linecap", "butt")
        .attr("stroke-width", (d) => w(widthOf(d.r)) + (d.halo ? 1.2 : 0))
        .attr("stroke", (d) => (d.halo ? t.boundary : colourOf(d.r)))
        .attr("stroke-opacity", (d) => (d.halo ? 1 : inkFor(d.r)))
        .attr("marker-end", (d) => `url(#${d.halo
          ? haloArrow : arrowFor(colourOf(d.r))})`);

      el.replaceChildren(svg.node());
      const tip = tooltip(el);
      interactive(all.filter((d) => !d.halo), tip, (d) => {
        const r = d.r;
        return `${r.aName} → ${r.bName}<br>`
          + `${(r.share * 100).toFixed(1)}% of `
          + `${isSubject(r.a) ? r.aName + "'s out-commuters"
            : r.bName + "'s in-commuters"}`
          + `<br>${r.n.toLocaleString()} workers`;
      });
    });
  }

  function renderChord(el, config, rows, t, width) {
    const d3 = global.d3;
    const { from, to, value } = config;
    if (!from || !to || !value) {
      el.textContent = "Pick the from, to, and value columns."; return;
    }
    rows = coerce(rows.slice(), value);
    // The taxonomy the visual pinned, if it pinned one. That is what keeps
    // a CIN need the same colour in this chart as in every other, which is
    // the whole reason the option exists -- and the chord ignored it.
    const fixed = taxonomy(config.taxonomy, t);
    rows = renamedRows(rows, [from, to], fixed);
    // What the chart is ABOUT, if the author said. Kept out of "Other"
    // and drawn in the accent hues, with everything else muted, so the
    // subject reads at a glance instead of being one of nine colours.
    const pin = String(config.highlight || "").split(",")
      .map((n) => n.trim()).filter(Boolean);
    const { names, fold } = edgeGroups(rows, from, to, fixed && fixed.order, pin);
    const colors = fixed
      ? names.map((n, i) => {
          const at = fixed.order.indexOf(n);
          // Anything the vocabulary does not name falls back to a slot,
          // taken from the end so it cannot collide with a pinned hue.
          return at >= 0 ? fixed.colors[at] : slotColors(names, t)[i];
        })
      : slotColors(names, t);
    // Muted for everything that is not the subject. Not grey-on-grey:
    // the partners still need telling apart from each other, so they keep
    // their own hues at half strength and the subject keeps full.
    const highlighted = new Set(pin);
    const ink = pin.length
      ? names.map((n, i) =>
          highlighted.has(n) ? t.series[i % t.series.length] : t.missing)
      : colors;
    const index = new Map(names.map((n, i) => [n, i]));
    const matrix = names.map(() => names.map(() => 0));
    for (const r of rows) {
      const a = index.get(fold(r[from])), b = index.get(fold(r[to]));
      if (a != null && b != null) matrix[a][b] += +r[value] || 0;
    }
    // Labels follow the ring rather than spiking out of it, so the room
    // they need is a band around the arc, not the length of the longest
    // name. That is most of the old margin given back to the circle.
    const labelRoom = 34;
    const size = Math.min(width, 620);
    const R = size / 2 - labelRoom;
    const chords = d3.chord().padAngle(0.04)
      .sortSubgroups(d3.descending)(matrix);
    const svg = svgRoot(size, size, t);
    const group = svg.append("g").selectAll("g").data(chords.groups).join("g");
    const groupArcs = group.append("path")
      .attr("d", d3.arc().innerRadius(R).outerRadius(R + 12))
      .attr("fill", (d) => ink[d.index]);
    // Labels ride along the arc, not out from it. Set radially they read
    // as spokes at every angle but the horizontal, which is what "at 90
    // degrees to the circle" looks like -- the eye has to travel around
    // the ring turning its head. A textPath keeps them on the curve.
    //
    // A path per group rather than one ring, because each label is
    // centred on its own arc and the bottom half has to be reversed.
    // Outside the band, not on it. On it, the text sat over saturated
    // fills -- dark on dark green and dark on purple -- and a label is
    // only useful if it can be read. Outside, it is always on the chart
    // surface, whose contrast is a known quantity.
    const BAND = 12;
    const LABEL_R = R + BAND + 3;
    const chordId = uid("dd-chord");
    const defs = svg.append("defs");

    // 0 is twelve o'clock and angles run clockwise, so the lower half --
    // between three and nine o'clock -- would carry its text upside down.
    // Those arcs are drawn the other way round instead.
    const arcPath = (a, b, flip) => {
      const at = (ang) => [
        (LABEL_R * Math.sin(ang)).toFixed(2),
        (-LABEL_R * Math.cos(ang)).toFixed(2),
      ];
      const [x1, y1] = at(flip ? b : a);
      const [x2, y2] = at(flip ? a : b);
      const large = Math.abs(b - a) > Math.PI ? 1 : 0;
      return `M${x1},${y1}A${LABEL_R},${LABEL_R} 0 ${large} ${flip ? 0 : 1} ${x2},${y2}`;
    };

    // How much ring a label may use: up to halfway to the arc on either
    // side of it, not the width of its own arc.
    //
    // Its own arc was the first answer and it is wrong twice over. A name
    // longer than its arc overflowed a path that stopped at the arc's
    // ends, and SVG clips a textPath at both -- which is how "Environment
    // and Planning" lost its E as well as its tail. And a real
    // distribution is lopsided: on March's data, Civic Life takes a
    // quarter of the ring and Economic Development a few degrees, so
    // sizing to the arc means the small categories can never be named at
    // all. The space between neighbours is the space actually free.
    const two = Math.PI * 2;
    const mids = chords.groups.map((g) => (g.startAngle + g.endAngle) / 2);
    const spans = mids.map((mid, i) => {
      const before = mids[(i - 1 + mids.length) % mids.length];
      const after = mids[(i + 1) % mids.length];
      const left = ((mid - before + two) % two) / 2;
      const right = ((after - mid + two) % two) / 2;
      // A tenth held back on each side, so two full labels never touch.
      return { mid, half: Math.min(left, right) * 0.9 };
    });

    group.each(function (d, i) {
      d.angle = mids[i];
      const { mid, half } = spans[i];
      const flip = mid > Math.PI / 2 && mid < (3 * Math.PI) / 2;
      const id = `${chordId}-${i}`;
      defs.append("path").attr("id", id)
        .attr("d", arcPath(mid - half, mid + half, flip));

      d3.select(this).append("text")
        // dy moves the text along the path's own "down", which points at
        // the centre on the top half and away from it on the flipped
        // bottom half. So the sign differs to put both outside the ring.
        .attr("dy", flip ? "0.95em" : "-0.4em")
        .attr("fill", "currentColor")
        .attr("data-room", (half * 2 * LABEL_R).toFixed(1))
        .append("textPath")
        .attr("href", `#${id}`)
        .attr("startOffset", "50%")
        .attr("text-anchor", "middle")
        .text(String(names[d.index]));
    });

    const ribbons = svg.append("g").selectAll("path").data(chords).join("path")
      .attr("d", d3.ribbon().radius(R - 2))
      // A ribbon takes the subject's colour from whichever end is the
      // subject, so a flow INTO Boone reads as Boone's as much as one
      // out of it. Coloured by source alone, half of the subject's own
      // traffic rendered in a partner's hue.
      .attr("fill", (d) =>
        pin.length && highlighted.has(names[d.target.index])
        && !highlighted.has(names[d.source.index])
          ? ink[d.target.index]
          : ink[d.source.index])
      .attr("fill-opacity", 0.7)
      .attr("stroke", t.surface).attr("stroke-width", 0.5);

    el.replaceChildren(svg.node());
    fitLabels(svg.node());
    const tip = tooltip(el);
    // Hovering a group isolates every flow touching it; a ribbon isolates
    // that one pair.
    interactive(groupArcs, tip, (d) =>
      tipHead(names[d.index]) + tipRow("total", d.value),
      { group: ribbons,
        related: (target, other) =>
          other.source.index === target.index ||
          other.target.index === target.index });
    interactive(ribbons, tip, (d) =>
      tipHead(`${names[d.source.index]} \u2192 ${names[d.target.index]}`) +
      tipRow("value", d.source.value) +
      (d.source.index !== d.target.index
        ? tipRow(`${names[d.target.index]} \u2192 ${names[d.source.index]}`,
                 d.target.value)
        : ""),
      { group: ribbons, related: (target, other) => target === other });
  }

  // Arc diagram: nodes on a baseline, arcs above, weight as stroke width.
  function renderArc(el, config, rows, t, width) {
    const d3 = global.d3;
    const { from, to, value } = config;
    if (!from || !to) { el.textContent = "Pick the from and to columns."; return; }
    if (value) rows = coerce(rows.slice(), value);
    const { names, fold } = edgeGroups(rows, from, to);
    const colors = slotColors(names, t);
    const index = new Map(names.map((n, i) => [n, i]));
    const margin = 40, baseline = 60;
    const xAt = d3.scalePoint(names, [-width / 2 + margin, width / 2 - margin]);
    const weights = rows.map((r) => (value ? +r[value] || 0 : 1));
    const w = d3.scaleSqrt()
      .domain([0, d3.max(weights) || 1]).range([1, 10]);
    const arcSpan = (a, b) => Math.abs(xAt(names[b]) - xAt(names[a]));
    const height = Math.min(
      420, baseline + margin + d3.max([120, width / 3.2]));
    const svg = svgRoot(width, height, t);
    const Y = height / 2 - baseline;
    svg.append("g").selectAll("path").data(rows).join("path")
      .attr("d", (r) => {
        const a = xAt(fold(r[from])), b = xAt(fold(r[to]));
        if (a == null || b == null) return null;
        const rad = Math.abs(b - a) / 2;
        return `M${a},${Y} A${rad},${rad} 0 0,${a < b ? 1 : 0} ${b},${Y}`;
      })
      .attr("fill", "none")
      .attr("stroke", (r) => colors[index.get(fold(r[from]))])
      .attr("stroke-opacity", 0.55)
      .attr("stroke-width", (r) => w(value ? +r[value] || 0 : 1));
    const arcPaths = svg.selectAll("path");
    const node = svg.append("g").selectAll("g").data(names).join("g")
      .attr("transform", (n) => `translate(${xAt(n)},${Y})`);
    node.append("circle").attr("r", 5)
      .attr("fill", (n, i) => colors[i])
      .attr("stroke", t.surface).attr("stroke-width", 1.5);
    node.append("text").attr("transform", "rotate(35)")
      .attr("x", 4).attr("y", 14).attr("fill", "currentColor")
      .text((n) => n);
    el.replaceChildren(svg.node());
    const tip = tooltip(el);
    interactive(arcPaths, tip, (r) =>
      tipHead(`${r[from]} \u2192 ${r[to]}`) +
      (value ? tipRow(value, r[value]) : ""),
      { group: arcPaths, related: (target, other) => target === other });
    interactive(node.select("circle"), tip, (n) => {
      const touching = rows.filter(
        (r) => fold(r[from]) === n || fold(r[to]) === n);
      const total = value
        ? touching.reduce((a, r) => a + (+r[value] || 0), 0)
        : touching.length;
      return tipHead(n) +
        tipRow("connections", touching.length) + tipRow("total", total);
    }, { group: arcPaths,
         related: (target, r) =>
           fold(r[from]) === target || fold(r[to]) === target });
    void arcSpan;
  }

  // The story map: two layers over one payload (see visuals/corpus.py).
  //   counties shaded by how many place-set ("regional") stories touch them
  //   dots at each story central, sized by story count, coloured by the
  //   precision the model actually claimed — place / block / county.
  // Both layers are hover-isolating and tappable.
  //: A newsroom map's dot colours, in legend order: what we collect first,
  //: then what we could, then what only exists on paper, as a page image, or
  //: on social media. Fixed, so a colour always means the same thing.
  const NEWSROOM_CATEGORIES = ["collected", "not collected", "print", "replica", "social"];

  //: The hue each category reaches for: collected green, not collected
  //: orange, print purple, replica yellow, social pink.
  const NEWSROOM_HUES = { "collected": 155, "not collected": 20, "print": 250,
    "replica": 42, "social": 335 };

  // Each category's colour, from the theme's own palette. NOT the first five
  // in order: the datadesk theme's first colour is the blue of its county
  // ramp, so "collected" dots vanished into the darkest counties. A colour
  // within 30 degrees of the ramp's hue is passed over, and each category
  // takes the nearest remaining colour to its hue, none twice. Thirty, not
  // more: at forty the datadesk theme lost its purple to the navy ramp and
  // "social" fell to a red beside "not collected"'s orange.
  function newsroomColours(t) {
    const hueOf = (c) => { const h = d3.hsl(c).h; return Number.isNaN(h) ? 0 : h; };
    const gap = (a, b) => { const d = Math.abs(a - b) % 360; return Math.min(d, 360 - d); };
    const ramp = hueOf(t.seqHigh || t.series[0]);
    const free = t.series.filter((c) => gap(hueOf(c), ramp) >= 30);
    const pool = free.length >= NEWSROOM_CATEGORIES.length ? free.slice() : t.series.slice();
    const out = {};
    for (const c of NEWSROOM_CATEGORIES) {
      let best = 0;
      pool.forEach((colour, i) => {
        if (gap(hueOf(colour), NEWSROOM_HUES[c]) < gap(hueOf(pool[best]), NEWSROOM_HUES[c])) best = i;
      });
      out[c] = pool.splice(best, 1)[0] || t.series[0];
    }
    return out;
  }

  // A map coloured by owner: each of the largest owners takes one of the
  // theme's colours, in the key's order, passing over any within 30 degrees
  // of the county ramp as above. Every other newsroom is the theme's quiet
  // grey, so the groups read against the whole state.
  function ownerColours(t, categories, minor) {
    const hueOf = (c) => { const h = d3.hsl(c).h; return Number.isNaN(h) ? 0 : h; };
    const gap = (a, b) => { const d = Math.abs(a - b) % 360; return Math.min(d, 360 - d); };
    const ramp = hueOf(t.seqHigh || t.series[0]);
    const named = categories.filter((c) => c !== minor);
    const free = t.series.filter((c) => gap(hueOf(c), ramp) >= 30);
    const pool = free.length >= named.length ? free : t.series;
    const out = {};
    named.forEach((c, i) => { out[c] = pool[i % pool.length]; });
    if (minor) out[minor] = t.other;
    return out;
  }

  // Collected against not is the distinction the map exists to show, and a
  // hue alone did not carry it: green beside orange at 4px on a shaded
  // county reads as one dot. Every newsroom we did NOT collect -- a website
  // we could have, a print edition, a page replica, a social feed -- is
  // ringed in ink; a collected one keeps the surface-coloured ring that
  // separates overlapping dots. Two encodings, so it also holds for a reader
  // who cannot tell the hues apart.
  function newsroomRing(t, category, outline) {
    // "No rings" is no ring. It used to swap the ink ring for one in the
    // surface colour, so a map set to draw none drew white rings on a light
    // page and dark ones on a dark page (2026-09-28).
    if (outline === "none") return { stroke: "none", width: 0, inked: false };
    // A thin near-black ring on every dot, whatever it is: a crisp edge
    // against the shading in either mode. Not the theme's ink, which is
    // white in dark mode.
    if (outline === "thin") return { stroke: "#161616", width: 0.5, inked: true };
    // Otherwise a collected dot keeps a surface-coloured hairline that
    // separates overlapping dots, and every kind we do not collect is ringed
    // in ink. Both are hairlines: a ring separates, it is not a colour, and
    // at 1-1.5px it read as one.
    return category === "collected"
      ? { stroke: t.surface, width: 0.5, inked: false }
      : { stroke: t.ink, width: 0.5, inked: true };
  }

  const PRECISION = { place: 0, block: 1, county: 2, state: 3, tract: 4 };

  //: The fixed ladder absolute banding cuts at, so one shade means one count
  //: on every map that uses it. Roughly logarithmic because the counts are:
  //: Missouri counties run 1..969 with a median of 44, and even steps would
  //: put almost every county in the first band.
  const ABSOLUTE_BANDS = [1, 2, 5, 10, 20, 50, 100, 200, 500];

  // WHAT A STORY MAP BANDS ON: the values of the counties it paints, not
  // every county the feed carries. The payload holds every county the
  // corpus touched -- 710 of them on the Missouri map -- while the map
  // paints 115. The 595 outside the frame have a median of 2 stories, so
  // the deciles came out at 1,1,1,2,2,4,7,20,44 and every Missouri county
  // (median 44, max 969) landed in the top band or two: the whole state
  // one flat colour. Over the counties actually shown the same cuts are
  // 15,22,30,38,44,56,70,92,184.
  //
  // `max` is read off the same counties for the same reason: whether there
  // is anything to put a scale on, and a frame with no stories in it must
  // not draw a key for somebody else's. Pure, like `storyMapBands`, which
  // takes its `values`.
  function paintedValues(areas, painted, valueOf, layerScale) {
    const inFrame = areas.filter((a) => painted.has(String(a.geoid)));
    return {
      max: d3.max(inFrame, valueOf) || 0,
      values: inFrame
        .map(valueOf)
        // On a layer 0 is a value (no one counted); on a story map it is
        // the absence of one.
        .filter((n) => (layerScale ? n != null : n > 0))
        .sort(d3.ascending),
    };
  }

  // THE STORY MAP'S BANDS, from the values it paints and nothing else:
  // how many steps, where they cut, the ramp, which shade a count gets and
  // what the key calls each band. Pure, so a test can hand it a list of
  // counts and read the bands back rather than reading this source.
  // `values` are the painted counties' values, ascending; `layerScale`,
  // when given, is a Census layer's own cuts, on which 0 is a value.
  function storyMapBands(values, config, layerScale, t) {
    // Bands are equal-count groups of the counties that actually have
    // stories, so the map stays informative whether it is a 500-article
    // sample or the whole corpus. config.bands: "fixed" restores the
    // March map's 1-2 / 3-5 / 6-9 / 10+ cuts; a number sets how many
    // steps the ramp has.
    //
    // HOW MANY STEPS IS NOW A SETTING, and it had to become one. Four
    // bands over a skewed count puts everything above the third
    // quartile in one colour: the Missouri map's top band read "12+"
    // while the counties in it held between 12 and 204 stories, so a
    // county with fifteen and one with two hundred were the same shade
    // and the map could not be read as a ranking at all.
    // DECILES BY DEFAULT. Four bands over a skewed count is not a
    // ranking: the Missouri map's top band read "12+" and held
    // counties with anything from 12 to 204 stories in one colour.
    // Ten is what the ramp can carry now that its steps are spaced by
    // lightness -- every adjacent pair differs by about 0.071 of
    // relative luminance, which is more separation than the old
    // four-band scale had. Twelve is the cap for the same reason: at
    // 0.059 it is still readable, and past that the palest steps stop
    // being tellable apart on a small county.
    const steps = config.bands === "fixed"
      ? 4
      : Math.min(12, Math.max(3, parseInt(config.bands, 10) || 10));
    // Cuts at i/steps, rising, de-duplicated. A count with many ties
    // can put two quantiles on the same number, which would draw two
    // bands covering the same range with one of them always empty.
    // RELATIVE OR ABSOLUTE, and the difference is what the colour means.
    //
    // Relative (the default) cuts at this map's own quantiles, so every
    // map uses the whole ramp and a county's shade is its RANK among the
    // counties drawn beside it. Read alone, that is what you want: a map
    // of six small counties should not be six shades of pale.
    //
    // Absolute cuts at a fixed ladder, so a shade means a COUNT and means
    // the same count on every map. Read next to another map, that is what
    // you want, and relative shading actively misleads -- two maps top out
    // at the same dark blue whether the county behind it holds fifteen
    // stories or two hundred.
    //
    // The ladder is roughly logarithmic because the counts are: Missouri
    // counties run from 1 to 969 and the median is 44, so even steps would
    // put almost every county in the first band.
    const cuts = layerScale ? layerScale.cuts : config.band_scale === "absolute"
      ? ABSOLUTE_BANDS
      : config.bands === "fixed" || values.length < steps * 2
        ? [2, 5, 9].slice(0, steps - 1)
        : Array.from({ length: steps - 1 }, (_, i) =>
            Math.max(1, Math.round(d3.quantile(values, (i + 1) / steps))))
            .reduce((kept, cut) => {
              if (!kept.length || cut > kept[kept.length - 1]) kept.push(cut);
              return kept;
            }, []);
    // SIZED AFTER THE CUTS, not from `steps`. `bandOf` can return at most
    // `cuts.length + 1`, and de-duplication drops any quantile that ties
    // with the one below it -- ten deciles over counties holding 1,1,1,2,2,4
    // survive as three or four distinct cuts. Built from `steps + 1` the
    // ramp then had shades no band could ever reach, so a map topped out at
    // a mid-tone and looked lighter than a map of smaller numbers whose
    // cuts happened to survive. The darkest band is now always `seqHigh`.
    const ramp = quantizeRamp(t.seqLow, t.seqHigh, cuts.length + 2);
    const missingValue = (n) => n == null || (!layerScale && !n);
    const bandOf = (n) => {
      if (missingValue(n)) return 0;
      for (let i = 0; i < cuts.length; i += 1) if (n <= cuts[i]) return i + 1;
      return cuts.length + 1;
    };
    const shadeFor = (n) => (missingValue(n) ? t.missing : ramp[bandOf(n)]);
    const lightMode = t.surface === LIGHT.surface;
    const countyEdge = (n) => {
      if (!n) return t.boundary;
      const c = d3.hsl(shadeFor(n));
      return (lightMode ? c.brighter(0.35) : c.darker(0.35)).formatHex();
    };
    // NOT `top`: that is a global in a browser (`window.top`), and
    // this only gets away with the name because it sits inside a
    // function. Hoisted to module scope it would throw
    // "Identifier 'top' has already been declared" and take the whole
    // chart library down with it -- which is exactly what happened to
    // a flat copy of this block.
    const highest = d3.max(values) || 0;
    // THE TOP BAND SAYS WHERE IT ENDS. "12+" hides the whole tail: the
    // reader cannot tell whether the darkest county holds 13 stories or
    // 204, which on this corpus is the difference between a flat map
    // and a very concentrated one.
    const bandLabels = ["0"].concat(
      cuts.map((cut, i) => {
        const from = i === 0 ? 1 : cuts[i - 1] + 1;
        return from === cut ? `${cut}` : `${from}–${cut}`;
      }),
      (() => {
        const from = cuts.length ? cuts[cuts.length - 1] + 1 : 1;
        return from >= highest ? `${from}` : `${from}–${highest}`;
      })()
    );
    return { steps, cuts, ramp, bandOf, shadeFor, countyEdge, highest, bandLabels };
  }

  // A LAYER'S VALUES IN ITS OWN UNITS. A story map's numbers are story
  // counts and read as integers; a Census layer's are a percent to a
  // tenth, a dollar to the dollar, or a median of years.
  function fmtValue(v, format) {
    if (v == null || Number.isNaN(Number(v))) return "";
    const n = Number(v);
    if (format === "percent") return `${n.toFixed(1)}%`;
    if (format === "dollars") return `$${Math.round(n).toLocaleString()}`;
    if (Math.abs(n) >= 100 || Number.isInteger(n)) return Math.round(n).toLocaleString();
    return n.toFixed(1);
  }

  // The bands of a layer's scale, worded: "no estimate", then a range per
  // band in the layer's units.
  function scaleLabels(layerScale, cuts, highest) {
    const f = (v) => fmtValue(v, layerScale.format);
    if (!cuts.length) return ["no estimate", `up to ${f(highest)}`];
    return ["no estimate"].concat(
      cuts.map((cut, i) => (i === 0 ? `up to ${f(cut)}` : `${f(cuts[i - 1])}–${f(cut)}`)),
      [`over ${f(cuts[cuts.length - 1])}`]
    );
  }

  // COINCIDENT NEWSROOMS are fanned out, not stacked. Outlets placed at the
  // same point -- a town's centre, one building, two papers of one owner --
  // drew as one dot: 235 on the Missouri map showed as 160, Joplin's five
  // newsrooms as one. Dots closer than a dot's width are gathered and laid
  // out on a sunflower spiral around where the first of them stands, so
  // each is its own dot with its own tooltip and none moves further than
  // its neighbours need. `xy` is projected [x, y] pairs; returns new ones.
  // The last spread, kept: a redraw at the same width places the same
  // points and would repeat about a million distance checks to reach the
  // same answer.
  let lastSpread = { key: null, out: null };
  function spreadCoincident(xy, radius) {
    const key = radius + ":" + xy.map(([x, y]) => `${x},${y}`).join(";");
    if (lastSpread.key === key) return lastSpread.out;
    const out = spreadPoints(xy, radius);
    lastSpread = { key, out };
    return out;
  }

  function spreadPoints(xy, radius) {
    const gap = radius * 2.2; // a dot's width and its ring
    const groups = [];
    xy.forEach(([x, y], i) => {
      const near = groups.find((g) => Math.hypot(g.x - x, g.y - y) < gap);
      if (near) near.members.push(i);
      else groups.push({ x, y, members: [i] });
    });
    const out = xy.map((p) => p.slice());
    for (const g of groups) {
      if (g.members.length < 2) continue;
      g.members.forEach((i, k) => {
        const d = gap * 0.62 * Math.sqrt(k + 0.5);
        const a = k * 2.39996; // the golden angle, in radians
        out[i] = [g.x + d * Math.cos(a), g.y + d * Math.sin(a)];
      });
    }
    // A fanned group can land on the next town's dots (St. Louis's
    // inner suburbs): any two still touching are eased apart, a little
    // at a time, and a dot nothing touches stays where it is.
    for (let pass = 0; pass < 40; pass++) {
      let moved = false;
      for (let i = 0; i < out.length; i++) {
        for (let j = i + 1; j < out.length; j++) {
          const dx = out[j][0] - out[i][0];
          const dy = out[j][1] - out[i][1];
          const dist = Math.hypot(dx, dy);
          if (dist >= gap - 0.01) continue;
          const push = (gap - dist) / 2;
          const [ux, uy] = dist > 0 ? [dx / dist, dy / dist] : [1, 0];
          out[i] = [out[i][0] - ux * push, out[i][1] - uy * push];
          out[j] = [out[j][0] + ux * push, out[j][1] + uy * push];
          moved = true;
        }
      }
      if (!moved) break;
    }
    return out;
  }

  // A LAYERED MAP. The payload carries the newsrooms as points, the
  // coverage shading as `areas`, and up to eight Census layers each with
  // its own areas and scale. One fill shows at a time -- two choropleths
  // cannot stack -- so the reader switches between them, and turns the
  // newsrooms on or off; each switch redraws the story map's renderer
  // with the chosen fill handed in as its scale.
  // What a redraw of a layered map must not forget: the layer chosen and
  // whether the newsrooms are on. Kept on the mount's state object, which
  // outlives the renderer, so a resize or a theme change draws the map
  // the reader had rather than the first layer with the newsrooms back on.
  function layerState(state, choices, points) {
    const known = choices.some((c) => c.id === state.active);
    return {
      active: known ? state.active : choices[0].id,
      showPoints: typeof state.showPoints === "boolean"
        ? state.showPoints
        : points.length > 0,
    };
  }

  // ---- CIVIC INTEREST AREAS (docs/CIVIC_INTEREST_MAPS.md) -----------------
  //
  // A civic interest area and its coverage density arrive as a FIGURE: every
  // shape already projected into the map's W x H frame on the server
  // (visuals/civic.py), with the values on the hexagons. Nothing here
  // projects or selects; it draws, in the visual's theme. Two figures of one
  // area share the frame, which is what lets the swipe lay one exactly over
  // the other.

  // The news-tie dot and the coverage ramp are this map's own colours, not a
  // theme slot: a warm dot that cannot be mistaken for a step of the blue
  // travel ramp, and a green that is not the area map's blue.
  const CIVIC = {
    light: { lift: "#b4501e", coverLow: "#f1efe7", coverHigh: "#2f6b2f", pale: "#f6f5f0" },
    dark: { lift: "#e07a45", coverLow: "#30332d", coverHigh: "#8fd17a", pale: "#262824" },
  };

  function civicPalette(t) {
    const rgb = [1, 3, 5].map((i) => parseInt((t.surface || "#ffffff").slice(i, i + 2), 16) / 255);
    const lum = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
    return lum < 0.4 ? CIVIC.dark : CIVIC.light;
  }

  // The area map's band for a value: 0 below the floor, then one step per cut
  // passed (floor 5, cuts 10 / 20 / 40 / 80: five steps).
  function civicBand(v, scale) {
    if (!(v >= scale.floor)) return 0;
    let k = 1;
    for (const c of scale.cuts) if (v >= c) k += 1;
    return k;
  }

  // Coverage tone, 0..1: stories a month on a log scale that stops at the
  // frequent tier (9+), so a city's hundreds read the same as a town's nine.
  function coverageTone(v, cap) {
    return Math.max(0, Math.min(1, Math.log1p(+v || 0) / Math.log1p(cap || 9)));
  }

  // Hexagon size for breadth: full at 8+ of the ten kinds of civic
  // information, down to 40% with none.
  function breadthScale(n, full) {
    return 0.4 + 0.6 * Math.min(1, (+n || 0) / (full || 8));
  }

  // The vertices of a projected hexagon path ("M x,y L x,y ... Z").
  function pathPoints(d) {
    const nums = String(d).match(/-?\d+(?:\.\d+)?/g) || [];
    const pts = [];
    for (let i = 0; i + 1 < nums.length; i += 2) pts.push([+nums[i], +nums[i + 1]]);
    return pts;
  }

  function scaledHex(d, c, k) {
    return "M" + pathPoints(d).map(([x, y]) =>
      `${(c[0] + (x - c[0]) * k).toFixed(1)},${(c[1] + (y - c[1]) * k).toFixed(1)}`).join("L") + "Z";
  }

  // Draw one figure into `parent` as an SVG that fills its width.
  function drawCivicFigure(parent, fig, measure, cfg, t) {
    const d3 = global.d3;
    const pal = civicPalette(t);
    const cover = measure === "coverage";
    const svg = d3.select(parent).append("svg")
      .attr("viewBox", `0 0 ${fig.W} ${fig.H}`).attr("width", "100%")
      .attr("role", "img").style("display", "block").style("font-family", FONT);
    const clip = uid("civic-clip");
    svg.append("defs").append("clipPath").attr("id", clip)
      .append("rect").attr("width", fig.W).attr("height", fig.H);
    const g = svg.append("g").attr("clip-path", `url(#${clip})`);

    // Hexagons first, borders over them, words on top.
    g.append("g").selectAll("path").data(fig.ring || []).join("path").attr("d", (d) => d)
      .attr("fill", "none").attr("stroke", t.grid).attr("stroke-width", 0.3);
    const hexes = fig.hexes || [];
    if (cover) {
      const tone = d3.interpolateLab(pal.coverLow, pal.coverHigh);
      const cap = (fig.scale && fig.scale.cap) || 9, full = (fig.scale && fig.scale.breadth_full) || 8;
      const bySize = cfg.breadth !== "hide";
      if (bySize) {
        g.append("g").selectAll("path").data(hexes).join("path").attr("d", (h) => h.d)
          .attr("fill", pal.pale).attr("stroke", t.surface).attr("stroke-width", 0.3);
      }
      g.append("g").selectAll("path").data(hexes).join("path")
        .attr("d", (h) => (bySize ? scaledHex(h.d, h.c, breadthScale(h.n, full)) : h.d))
        .attr("fill", (h) => tone(coverageTone(h.v, cap)))
        .attr("stroke", t.surface).attr("stroke-width", 0.3)
        .append("title").text((h) => `${(+h.v).toFixed(1)} stories a month; ${h.n || 0} of 10 kinds of civic information`);
    } else {
      const scale = fig.scale || { floor: 5, cuts: [10, 20, 40, 80] };
      const ramp = quantizeRamp(t.seqLow, t.seqHigh, scale.cuts.length + 2);
      g.append("g").selectAll("path").data(hexes).join("path").attr("d", (h) => h.d)
        .attr("fill", (h) => (civicBand(h.v, scale) ? ramp[civicBand(h.v, scale)] : t.missing))
        .attr("stroke", t.surface).attr("stroke-width", 0.3)
        .append("title").text((h) => `How local: ${Math.round(h.v)} (home = 100)`);
      if (cfg.news_ties !== "hide") {
        const lifted = hexes.filter((h) => h.lift >= 0.1);
        const r = lifted.length ? Math.hypot(...pathPoints(lifted[0].d)[0].map((v, i) => v - lifted[0].c[i])) : 0;
        g.append("g").selectAll("circle").data(lifted).join("circle")
          .attr("cx", (h) => h.c[0]).attr("cy", (h) => h.c[1])
          .attr("r", (h) => r * (h.lift >= 0.5 ? 0.7 : h.lift >= 0.25 ? 0.5 : 0.3))
          .attr("fill", pal.lift);
      }
    }
    const homeD = (fig.counties || []).filter((c) => c.home).map((c) => c.d);
    g.append("g").selectAll("path").data(fig.counties || []).join("path").attr("d", (c) => c.d)
      .attr("fill", "none").attr("stroke", t.boundary).attr("stroke-width", cover ? 0.5 : 0.75);
    if (fig.market) {
      g.append("path").attr("d", fig.market).attr("fill", "none")
        .attr("stroke", cover ? t.muted : t.ink).attr("stroke-width", cover ? 0.7 : 1.05)
        .attr("stroke-dasharray", "3.4 2");
    }
    g.append("g").selectAll("path").data(homeD).join("path").attr("d", (d) => d)
      .attr("fill", "none").attr("stroke", t.muted).attr("stroke-width", cover ? 0.8 : 1.1);
    g.append("g").selectAll("line").data(fig.leaders || []).join("line")
      .attr("x1", (l) => l[0]).attr("y1", (l) => l[1]).attr("x2", (l) => l[2]).attr("y2", (l) => l[3])
      .attr("stroke", t.ink).attr("stroke-width", 0.5);
    g.append("g").selectAll("circle").data(fig.dots || []).join("circle")
      .attr("cx", (p) => p[0]).attr("cy", (p) => p[1]).attr("r", 1.1)
      .attr("fill", (p) => (p[2] === "ink" ? t.ink : t.muted));
    g.append("g").selectAll("text").data(fig.labels || []).join("text")
      .attr("x", (l) => l.x).attr("y", (l) => l.y).attr("text-anchor", (l) => l.anchor || "start")
      .attr("font-size", (l) => l.size).attr("font-weight", (l) => l.weight || 400)
      .attr("font-style", (l) => (l.italic ? "italic" : null))
      // The home town's name may sit wholly on its own dark hexagons, in
      // the surface colour there.
      .attr("fill", (l) => (l.on_dark ? t.surface : l.muted ? t.muted : t.ink)).text((l) => l.text);
    return svg.node();
  }

  // The key under a civic map: the travel ramp and news-tie dots, or the
  // coverage gradient and the breadth sizes. Words at the ends, no counts.
  function civicLegend(fig, measure, cfg, t) {
    // Built node by node: the tooltip is the runtime's one innerHTML writer.
    const pal = civicPalette(t);
    const NS = "http://www.w3.org/2000/svg";
    const legend = document.createElement("div");
    legend.className = "dd-legend";
    const strip = (stops) => {
      const s = document.createElement("span");
      Object.assign(s.style, { display: "inline-block", width: "72px", height: "9px",
        verticalAlign: "middle", margin: "0 5px", background: `linear-gradient(to right,${stops.join(",")})` });
      return s;
    };
    const glyphs = (width, shapes) => {
      const svg = document.createElementNS(NS, "svg");
      svg.setAttribute("width", width);
      svg.setAttribute("height", 14);
      svg.style.verticalAlign = "middle";
      svg.style.margin = "0 4px";
      for (const [tag, attrs] of shapes) {
        const node = document.createElementNS(NS, tag);
        for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
        svg.appendChild(node);
      }
      return svg;
    };
    const hex = (x, r, fill) => {
      // Corners built apart from the attribute: a points key followed by
      // an array literal is how a theme's dot palette is spelled, and the
      // palette tests read every one.
      const corners = [0, 1, 2, 3, 4, 5].map((i) => {
        const a = (Math.PI / 180) * (60 * i - 30);
        return `${(x + r * Math.cos(a)).toFixed(1)},${(7 + r * Math.sin(a)).toFixed(1)}`; });
      return ["polygon", { fill, points: corners.join(" ") }];
    };
    const item = (...parts) => {
      const s = document.createElement("span");
      s.append(...parts.map((p) => (typeof p === "string" ? document.createTextNode(p) : p)));
      legend.appendChild(s);
    };
    if (measure === "coverage") {
      const tone = global.d3.interpolateLab(pal.coverLow, pal.coverHigh);
      item("Stories a month: rarely", strip([0, 0.25, 0.5, 0.75, 1].map(tone)), "several a week or more");
      if (cfg.breadth !== "hide") {
        item("Breadth", glyphs(58, [hex(7, 2.6, tone(1)), hex(25, 4.3, tone(1)), hex(47, 6.5, tone(1))]),
          "few kinds \u2192 8+ of 10 kinds of civic information");
      }
    } else {
      const scale = fig.scale || { floor: 5, cuts: [10, 20, 40, 80] };
      const ramp = quantizeRamp(t.seqLow, t.seqHigh, scale.cuts.length + 2).slice(1);
      item(`How local, home = 100: ${scale.floor}`, strip(ramp), `${scale.cuts[scale.cuts.length - 1]}+`);
      if (cfg.news_ties !== "hide" && (fig.hexes || []).some((h) => h.lift >= 0.1)) {
        const shapes = [];
        for (const [x, k] of [[8, 0.3], [30, 0.5], [54, 0.7]]) {
          shapes.push(hex(x, 6, ramp[2]));
          shapes.push(["circle", { cx: x, cy: 7, r: (6 * k).toFixed(1), fill: pal.lift }]);
        }
        item("News ties add", glyphs(72, shapes), "10%, 25%, 50%+");
      }
    }
    return legend;
  }

  function renderCivicMap(el, config, data, opts, t, width, measure) {
    if (!data || !Array.isArray(data.hexes) || !data.hexes.length) {
      el.textContent = measure === "coverage"
        ? "Nothing to draw yet: name the civic interest area map on the Look step, and the months on the Data step."
        : "Nothing to draw yet: name the table, town and area on the Look step.";
      return;
    }
    const box = document.createElement("div");
    box.className = "dd-civic";
    el.appendChild(box);
    drawCivicFigure(box, data, measure, config, t);
    el.appendChild(civicLegend(data, measure, config, t));
  }

  // THE SWIPE. The right map underneath, the left over it, cut at the divider;
  // the grip sits small at the divider's foot so it never covers the town at
  // the centre of the frame. Drag anywhere, or use the arrow keys.
  function renderSwipe(el, config, data, opts, t, width) {
    const left = data && data.left, right = data && data.right;
    if (!left || !right || !left.figure || !right.figure) {
      el.textContent = "Choose a map for each side of the swipe.";
      return;
    }
    const state = (opts && opts.state) || {};
    let at = typeof state.swipeAt === "number" ? state.swipeAt : 0.5;
    const measureOf = (side) => (side.kind === "coveragemap" ? "coverage" : "area");
    const stage = document.createElement("div");
    stage.className = "dd-swipe";
    stage.tabIndex = 0;
    stage.setAttribute("role", "slider");
    stage.setAttribute("aria-label", "Swipe between the two maps");
    Object.assign(stage.style, { position: "relative", overflow: "hidden", touchAction: "none",
      userSelect: "none", cursor: "ew-resize", outline: "none" });
    const layer = (side) => {
      const div = document.createElement("div");
      // Opaque: the right map must not show through the left one's gaps,
      // or both maps' labels print on the same side of the divider.
      Object.assign(div.style, { position: "absolute", inset: "0", background: t.surface });
      drawCivicFigure(div, side.figure, measureOf(side), side.config || {}, t);
      stage.appendChild(div);
      return div;
    };
    // The stage takes the figure's shape: the layers are absolute.
    const sizer = document.createElement("div");
    sizer.style.paddingTop = `${(100 * right.figure.H) / right.figure.W}%`;
    stage.appendChild(sizer);
    layer(right);
    const upper = layer(left);
    const tag = (text, side) => {
      const s = document.createElement("span");
      s.textContent = text;
      Object.assign(s.style, { position: "absolute", top: "6px", [side]: "6px", font: `600 12px ${FONT}`,
        background: t.surface, color: t.ink, padding: "2px 6px", border: `1px solid ${t.boundary}` });
      stage.appendChild(s);
    };
    const name = (side) => (side.kind === "coveragemap" ? "Coverage density" : "Civic interest area");
    tag(name(left), "left");
    tag(name(right), "right");
    const divider = document.createElement("div");
    Object.assign(divider.style, { position: "absolute", top: "0", bottom: "0", width: "0",
      borderLeft: `1.5px solid ${t.ink}` });
    const grip = document.createElement("span");
    grip.textContent = "⇆";
    Object.assign(grip.style, { position: "absolute", bottom: "8px", left: "-10px", width: "18px", height: "18px",
      borderRadius: "50%", background: t.surface, border: `1.5px solid ${t.ink}`, color: t.ink,
      display: "grid", placeItems: "center", fontSize: "9px", lineHeight: "1" });
    divider.appendChild(grip);
    stage.appendChild(divider);
    const place = () => {
      divider.style.left = `${at * 100}%`;
      upper.style.clipPath = `inset(0 ${(1 - at) * 100}% 0 0)`;
      stage.setAttribute("aria-valuenow", String(Math.round(at * 100)));
      state.swipeAt = at;
    };
    let drag = false;
    const move = (x) => { const r = stage.getBoundingClientRect(); at = Math.min(1, Math.max(0, (x - r.left) / r.width)); place(); };
    stage.addEventListener("pointerdown", (e) => { drag = true; stage.setPointerCapture(e.pointerId); move(e.clientX); });
    stage.addEventListener("pointermove", (e) => { if (drag) move(e.clientX); });
    stage.addEventListener("pointerup", () => { drag = false; });
    stage.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") { at = Math.max(0, at - 0.05); place(); e.preventDefault(); }
      if (e.key === "ArrowRight") { at = Math.min(1, at + 0.05); place(); e.preventDefault(); }
    });
    el.appendChild(stage);
    place();
    const keys = document.createElement("div");
    Object.assign(keys.style, { display: "grid", gridTemplateColumns: "1fr 1fr", gap: "12px" });
    for (const side of [left, right]) {
      const col = document.createElement("div");
      const head = document.createElement("strong");
      head.textContent = name(side);
      col.append(head, civicLegend(side.figure, measureOf(side), side.config || {}, t));
      keys.appendChild(col);
    }
    el.appendChild(keys);
  }

  function renderLayerMap(el, config, data, opts, t, width) {
    const payload = data || {};
    const points = payload.points || [];
    const coverage = payload.areas || [];
    const layers = payload.layers || [];
    const meta = payload.meta || {};
    if (!points.length && !coverage.length && !layers.length) {
      el.textContent = meta.empty_because || "Nothing to draw.";
      return;
    }
    const wrap = document.createElement("div");
    wrap.className = "dd-layermap";
    const control = document.createElement("div");
    control.className = "dd-layers";
    const map = document.createElement("div");
    wrap.append(control, map);
    el.replaceChildren(wrap);

    const choices = [];
    if (coverage.length) choices.push({ id: "coverage", label: "Coverage" });
    for (const layer of layers) choices.push({ id: layer.id, label: layer.label, layer });
    choices.push({ id: "none", label: "No shading" });
    const state = (opts && opts.state) || {};
    // One array, so "the newsrooms are off" is the same points every time
    // and a layer switch with them off still refills rather than redraws.
    const NO_POINTS = [];
    let drawn = null;
    let { active, showPoints } = layerState(state, choices, points);
    const group = uid("dd-layer");

    const head = document.createElement("span");
    head.className = "dd-layers-head";
    head.textContent = "Shade by";
    control.appendChild(head);
    for (const c of choices) {
      const label = document.createElement("label");
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = group;
      radio.value = c.id;
      radio.checked = c.id === active;
      radio.addEventListener("change", () => {
        active = state.active = c.id;
        draw();
      });
      label.append(radio, c.label);
      control.appendChild(label);
    }
    if (points.length) {
      const label = document.createElement("label");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = showPoints;
      box.addEventListener("change", () => {
        showPoints = state.showPoints = box.checked;
        draw();
      });
      label.append(box, "Newsrooms");
      control.appendChild(label);
    }

    function draw() {
      const chosen = choices.find((c) => c.id === active);
      const composed = {
        points: showPoints ? points : NO_POINTS,
        areas: [],
        meta: { ...meta, unit: "stories", scale: null },
      };
      if (chosen && chosen.layer) {
        composed.areas = chosen.layer.areas || [];
        composed.meta.scale = {
          label: chosen.layer.label,
          format: chosen.layer.format,
          cuts: chosen.layer.cuts || [],
          unreliable: chosen.layer.unreliable || 0,
        };
      } else if (chosen && chosen.id === "coverage") {
        composed.areas = coverage;
      }
      if (!composed.points.length && !composed.areas.length) {
        map.textContent = "Nothing shown: choose a layer, or turn the newsrooms on.";
        // The sentence replaced the svg, so there is nothing left to refill.
        drawn = null;
        return;
      }
      if (drawn && drawn.refill(composed)) return;
      drawn = null;
      const drawing = renderStoryMap(map, config, composed, opts, t, width);
      if (drawing && drawing.then) drawing.then((handle) => { drawn = handle || null; });
    }
    draw();
    return { redraw: draw };
  }

  function renderStoryMap(el, config, data, opts, t, width) {
    const d3 = global.d3;
    const payload = Array.isArray(data) ? { points: data, areas: [] } : (data || {});
    const points = payload.points || [];
    const areas = payload.areas || [];
    // WHAT THE NUMBERS COUNT. A story map of stories counts stories; one of
    // the outlet registry counts newsrooms, and says so in its key and its
    // tooltips. The shading reads whichever count the layer carries.
    // Reassignable: a layer switch changes the scale, the unit and the
    // values, and nothing else (`refill`).
    let unit = (payload.meta || {}).unit || "stories";
    // A Census layer carries `value`, which may be null (no estimate) and
    // may be 0 (an estimate of none); a story layer carries counts.
    const valueOf = (a) => a.value !== undefined
      ? (a.value == null ? null : Number(a.value))
      : Number(a.stories ?? a.newsrooms ?? 0);
    // A newsroom dot is coloured by what the outlet is, not sized by a count:
    // every outlet is one outlet.
    const byCategory = points.some((p) => p.category);
    const categories = (payload.meta || {}).categories || NEWSROOM_CATEGORIES;
    // A LAYERED MAP HANDS THE SCALE IN. Its cuts are made on the server
    // over the whole state, in the layer's own units, and its cells can
    // be unreliable -- hatched, not shaded (docs/LAYERED_MAP.md).
    let layerScale = (payload.meta || {}).scale || null;
    // Counties unless the layer says tracts; ids are 5 or 11 digits.
    const geoLevel = (payload.meta || {}).level === "tract" ? "tracts" : "counties";
    // The renderer's choice first -- clear of the shading ramp -- then the
    // author's, a slot in the same palette so it follows the theme.
    // Or by who owns it: the feed names the owners and the one line for
    // everything else, and the dots take their colours in that order.
    const byOwner = byCategory && (payload.meta || {}).colour_by === "owner";
    const minor = byOwner ? (payload.meta || {}).minor || "" : "";
    const palette = byOwner ? ownerColours(t, categories, minor)
      : byCategory ? newsroomColours(t) : {};
    for (const c of NEWSROOM_CATEGORIES) {
      const slot = parseInt(config[`colour_${c.replace(/ /g, "_")}`], 10);
      if (slot >= 1 && t.series[slot - 1]) palette[c] = t.series[slot - 1];
    }
    const colourOf = (c) => palette[c] || t.missing;
    if (!points.length && !areas.length) {
      // "No mapped stories" is true and useless: it does not say whether
      // the slice is empty, whether the newsrooms chosen published
      // nothing, or whether the map is centred on a place none of them
      // write about -- which is what happens to a duplicated map
      // retargeted at one county and still filtered to another's
      // newsrooms. The feed says which of those it is.
      const why = (payload.meta || {}).empty_because;
      el.textContent = why || "No mapped stories.";
      return;
    }

    // Which states' boundaries to load. The fill decides; a dot decides
    // only when the boundaries are the one national county file, because
    // at tract level a newsroom across the state line (KCMO in Kansas,
    // KHQA in Illinois) would ask for a state's tracts that are not kept.
    const ids = [
      ...areas.map((a) => String(a.geoid || "")),
      ...(geoLevel === "tracts" ? [] : points.map((p) => String(p.geoid || ""))),
    ].filter(Boolean);

    return boundaries(opts.geoBase, geoLevel, ids, opts.geoUrls).then((features) => {
      // Focus decides the frame, never what is drawn: every county in
      // view is painted, so a state without stories reads as "none"
      // rather than as a hole in the map.
      const focus = String(config.focus || "").trim();
      const chosen = Array.isArray(config.frame) ? config.frame.map(String) : [];
      // By county, which frames a tract by the county it is in; and when
      // nothing is chosen, the states carrying most of the stories, so a
      // handful of distant mentions do not zoom the map out to the country.
      let framed = framedBy(features, focus, chosen, (f) => String(f.id).slice(0, 5), (all) => {
        const weight = new Map();
        for (const a of areas) {
          const st = String(a.geoid).slice(0, 2);
          weight.set(st, (weight.get(st) || 0) + valueOf(a));
        }
        for (const p of points) {
          const st = String(p.geoid || "").slice(0, 2);
          if (st) weight.set(st, (weight.get(st) || 0) + (p.stories || 1));
        }
        const total = [...weight.values()].reduce((a, b) => a + b, 0);
        const keep = new Set(
          [...weight].filter(([, n]) => n >= total * 0.02).map(([st]) => st));
        return all.filter((f) => keep.has(String(f.id).slice(0, 2)));
      });
      if (!framed.length) framed = features;
      // An explicit focus draws only that geography — the March map is
      // Missouri and nothing else. Auto-framing keeps every county in
      // view so no state reads as a hole.
      //
      // A FRAME GIVEN AS A LIST IS A FOCUS TOO. The places step frames a
      // map on the whole state, or on counties an author names, as a list
      // with no focus code -- and read as "auto" it drew every county the
      // boundary file loaded for dots elsewhere, so a Missouri map showed
      // Kansas and Illinois around it (2026-09-28).
      const focused = chosen.length > 0 || /^\d{2,5}$/.test(focus);
      const shown = focused ? framed : features;
      const inFrame = new Set(shown.map((f) => String(f.id).slice(0, 2)));
      // The counties this map actually paints. Declared here because the
      // scale, the legend's gate and the cuts all read it, and `const`
      // is not hoisted -- used above its declaration it throws.
      //
      // It follows the frame wherever that came from: an explicit
      // `config.frame`, a focus, or the auto weighting above.
      const painted = new Set(shown.map((f) => String(f.id)));
      // WHAT A LAYER SWITCH CHANGES, and all it changes: the value on
      // each county, the cuts, the ramp and the legend. A switch used to
      // run the whole renderer again -- reframing, re-projecting and
      // regenerating every path, which is the entire cost of a draw --
      // to end up with the same shapes in different colours.
      const shadingOf = (areas, layerScale) => {
        const byCounty = new Map(areas.map((a) => [String(a.geoid), valueOf(a)]));
        const areaOf = new Map(areas.map((a) => [String(a.geoid), a]));
        const { max, values } = paintedValues(areas, painted, valueOf, layerScale);
        return { byCounty, areaOf, max, values, ...storyMapBands(values, config, layerScale, t) };
      };
      let { byCounty, areaOf, max, values, cuts, ramp, shadeFor, countyEdge, highest, bandLabels } = shadingOf(areas, layerScale);

      const projection = d3.geoAlbersUsa().fitSize(
        [width, Math.round(width * 0.62)],
        { type: "FeatureCollection", features: framed });
      const path = d3.geoPath(projection);
      const height = Math.round(width * 0.62);
      const svg = svgRoot(width, height, t, { centred: false });
      const clipId = uid("dd-clip");
      svg.append("clipPath").attr("id", clipId)
        .append("rect").attr("width", width).attr("height", height);
      const frame = svg.append("g").attr("clip-path", `url(#${clipId})`);
      // HATCHING for a cell the survey cannot really say: the margin is
      // wider than 30% of the estimate, so it is neither shaded (which
      // would assert a value) nor blank (which would say none).
      const hatchId = uid("dd-hatch");
      const hatch = svg.append("defs").append("pattern")
        .attr("id", hatchId).attr("width", 6).attr("height", 6)
        .attr("patternUnits", "userSpaceOnUse");
      hatch.append("rect").attr("width", 6).attr("height", 6).attr("fill", t.missing);
      hatch.append("path").attr("d", "M0,6 L6,0")
        .attr("stroke", t.boundary).attr("stroke-width", 1.2);
      const unreliable = (f) => {
        const a = areaOf.get(String(f.id));
        return Boolean(layerScale && a && a.unreliable);
      };

      const counties = frame.append("g").selectAll("path").data(shown).join("path")
        .attr("d", path)
        .attr("stroke-width", 0.6);
      // The two attributes a switch rewrites, over the paths already drawn.
      const paint = () => counties
        .attr("fill", (f) => (unreliable(f)
          ? `url(#${hatchId})` : shadeFor(byCounty.get(String(f.id)))))
        // A SHADED COUNTY IS OUTLINED IN ITS OWN COLOUR, SHIFTED. The
        // boundary grey sits close to the ramp's pale end, so neighbouring
        // counties in the same band -- 63 of 115 on the outlet map -- merged
        // into one shape. A white hairline separated them and overwhelmed
        // the map (2026-09-28); the county's own fill, a step lighter in
        // light mode and a step darker in dark, marks the edge and keeps the
        // colours. A county with nothing keeps the grey, which reads
        // against its fill.
        .attr("stroke", (f) => countyEdge(byCounty.get(String(f.id))));
      paint();

      const r = d3.scaleSqrt()
        .domain([0, d3.max(points, (p) => p.stories || 1) || 1])
        .range([2.5, Math.max(9, width / 45)]);
      // Centrals outside the frame are counted, not drawn floating in
      // whitespace (the artifact listed them as "beyond the frame").
      const visible = focused
        ? points.filter((p) => inFrame.has(String(p.geoid || "").slice(0, 2)))
        : points;
      const beyond = points.length - visible.length;
      const placed = visible.filter(
        (p) => p.lon != null && p.lat != null && projection([p.lon, p.lat]));
      // Collected last, so a collected dot is never hidden under one we
      // did not collect.
      if (byCategory) placed.sort((a, b) =>
        (a.category === "collected") - (b.category === "collected"));
      // By owner, the small grey dots go down first and the owners' dots
      // over them, each with a surface-coloured ring to part it from the next.
      if (byOwner) placed.sort((a, b) => (a.category !== minor) - (b.category !== minor));
      const ringOf = (p) => !byOwner ? newsroomRing(t, p.category, config.outline)
        : p.category === minor ? { stroke: "none", width: 0, inked: false }
          : { stroke: t.surface, width: 1, inked: false };
      // A story dot is sized by its count and may overlap; a newsroom dot is
      // one outlet, and two at one point must both be seen. Small enough
      // that a city's dozen fit its county, large enough to point at:
      // 4.8px on a 960px map.
      const dotR = Math.max(3.5, width / 200);
      const at = placed.map((p) => projection([p.lon, p.lat]));
      const xy = byCategory ? spreadCoincident(at, dotR) : at;
      const dots = frame.append("g").selectAll("circle").data(placed).join("circle")
        .attr("transform", (p, i) => `translate(${xy[i]})`)
        // An owner's dot a little larger than a newsroom's usual, and one of
        // "all other" under half of it: the eye goes to the groups.
        .attr("r", (p) => (byOwner ? (p.category === minor ? dotR * 0.42 : dotR * 1.15)
          : byCategory ? dotR : r(p.stories)))
        .attr("fill", (p) => byCategory ? colourOf(p.category) :
          (t.points || t.series)[PRECISION[p.level] ?? 0] ||
          t.series[PRECISION[p.level] ?? 0])
        .attr("fill-opacity", (p) => (byOwner ? (p.category === minor ? 0.9 : 1)
          : byCategory && p.category === "collected" ? 1 : 0.85))
        .attr("stroke", (p) => (byCategory ? ringOf(p).stroke : t.surface))
        .attr("stroke-width", (p) => (byCategory ? ringOf(p).width : 1));

      el.replaceChildren(svg.node());
      // By owner the tip docks clear of the dots: over the map it would hide
      // the very newsrooms the hover has just picked out.
      const tip = byOwner ? tooltip(el, () => dots.nodes()) : tooltip(el);
      // An unshaded newsroom map has no areas to count from; its counties'
      // counts come in `meta.located`.
      const located = (payload.meta || {}).located || null;
      const bindCounties = () => interactive(counties, tip, (f) => {
        const n = located ? located[String(f.id)] : byCounty.get(String(f.id));
        if (layerScale) {
          const a = areaOf.get(String(f.id));
          const shown = a && a.value != null
            ? fmtValue(a.value, layerScale.format) +
              (a.moe != null ? ` ± ${fmtValue(a.moe, layerScale.format)}` : "")
            : "no estimate";
          return tipHead((a && a.name) || f.properties.name || f.id) +
            tipRow(layerScale.label, shown) +
            // A derived layer says what it was made from: the stories
            // and the residents behind the rate.
            (a && a.note ? tipRow("from", a.note) : "") +
            (unreliable(f) ? tipRow("reliability", "margin too wide to shade") : "");
        }
        return tipHead(f.properties.name || f.id) +
          // Every story that mentions a place in this county. The label
          // used to name the scope the shading was filtered to; there is
          // no filter now, so it says what it counts.
          tipRow(unit === "stories" ? "stories mentioning it" : `${unit} located here`, n || 0);
      }, { group: counties, related: (target, other) => target === other });
      bindCounties();
      interactive(dots, tip, (p) => byCategory ?
        tipHead(p.name) +
        // "status", not "kind": collected, not collected, print, replica
        // and social say where a newsroom stands in the study, not what
        // sort of newsroom it is.
        tipRow("status", p.status || p.category) +
        tipRow("place", p.place) +
        tipRow("county", p.county) +
        tipRow("owner", p.owner) +
        tipRow("website", p.website) +
        tipRow("articles in March 2026", p["articles in March 2026"]) :
        tipHead(p.place || p.geoid) +
        tipRow("precision", p.level) +
        tipRow("stories", p.stories) +
        tipRow("publishers", p.publishers),
        // By owner, pointing at one newsroom keeps every newsroom of the
        // same owner and fades the rest: where a group publishes is the
        // pattern the map is for. A newsroom with no owner on record is
        // related to itself alone.
        // The counties fade with them: a pale dot on a grey county is
        // hard to tell from a kept one.
        // The kept dots grow by a third and take a ring in a darker shade
        // of their own colour. A near-black ring was tried first and read
        // as a different kind of mark (2026-12-30).
        { group: dots, backdrop: byOwner ? counties : null,
          mark: byOwner ? (node, on) => {
            const dot = d3.select(node);
            if (node.dataset.r === undefined) {
              node.dataset.r = dot.attr("r");
              node.dataset.stroke = dot.attr("stroke");
              node.dataset.strokeWidth = dot.attr("stroke-width");
            }
            dot.attr("r", on ? node.dataset.r * 1.3 : node.dataset.r)
              .attr("stroke", on ? d3.color(dot.attr("fill")).darker(1.1) : node.dataset.stroke)
              .attr("stroke-width", on ? 1.5 : node.dataset.strokeWidth);
          } : null,
          related: (target, other) => target === other ||
            (byOwner && !!target.owner && target.owner === other.owner) });

      // Two legends: the dot precisions and the shading thresholds.
      let key = null;
      const showLegend = () => {
        if (key) key.remove();
        key = storyMapLegend(t, {
          byCategory, byOwner, minor, categories, placed, colourOf, outline: config.outline, max,
          layerScale, unit, cuts, highest, bandLabels, ramp, values, beyond,
        });
        el.prepend(key);
      };
      showLegend();

      // A HANDLE FOR THE LAYERED MAP. `refill` takes the same payload the
      // renderer takes and answers whether it could be drawn by changing
      // the fills alone; anything that would move a shape or a dot -- a
      // different level, a different set of points -- is refused, and the
      // caller draws again from the top.
      return {
        refill(next) {
          const meta = (next || {}).meta || {};
          if ((meta.level === "tract" ? "tracts" : "counties") !== geoLevel) return false;
          if ((next.points || []) !== points) return false;
          layerScale = meta.scale || null;
          unit = meta.unit || "stories";
          ({ byCounty, areaOf, max, values, cuts, ramp, shadeFor, countyEdge, highest, bandLabels } = shadingOf(next.areas || [], layerScale));
          paint();
          bindCounties();
          showLegend();
          return true;
        },
      };
    }, unavailable(el)).catch(undrawable(el));
  }

  // The story map's legend: the newsroom kinds or the point precisions,
  // the shading ramp with its marks, and how many points fell beyond the
  // frame. Everything it needs arrives in `s`; it reads no config, so
  // what the renderer reads stays in the renderer.
  function storyMapLegend(t, s) {
    const d3 = global.d3;
    const { byCategory, byOwner, minor, categories, placed, colourOf, outline, max, layerScale,
      unit, cuts, highest, bandLabels, ramp, values, beyond } = s;
    const legend = document.createElement("div");
    legend.className = "dd-legend";
    if (byCategory) {
      for (const c of categories) {
        if (!placed.some((p) => p.category === c)) continue;
        const { item, swatch } = swatchItem(c, colourOf(c), { swatch: "dd-swatch round" });
        // The key shows the ring the dot wears.
        const ring = newsroomRing(t, c, outline);
        if (ring.inked) swatch.style.boxShadow = `inset 0 0 0 ${ring.width}px ${ring.stroke}`;
        if (byOwner) swatch.style.boxShadow = "";   // an owner's dot wears no ink ring, on the map or here
        // "All other newsrooms" is the small dot on the map, and in the key.
        if (byOwner && c === minor) swatch.style.transform = "scale(0.45)";
        legend.appendChild(item);
      }
    }
    for (const level of byCategory ? [] : ["place", "block", "county"]) {
      if (!placed.some((p) => p.level === level)) continue;
      const colour = (t.points || t.series)[PRECISION[level]] || t.series[PRECISION[level]];
      legend.appendChild(swatchItem(level, colour, { swatch: "dd-swatch round" }).item);
    }
    if (max) {
      // A STRIP, NOT A CHIP PER BAND. Every band used to carry its own
      // swatch AND its own text; at ten bands that is eleven labelled
      // chips like "143-208" laid across the top of the map, which does
      // not fit and wraps into a paragraph of numbers.
      //
      // A ramp is one object, so it is drawn as one: the swatches butt
      // together and only a few boundaries are written under it. That
      // is how a reader uses a choropleth key anyway -- to place a
      // shade between two ends, not to look up an exact band.
      const scale = document.createElement("span");
      scale.className = "dd-ramp";
      scale.append(document.createTextNode(
        layerScale ? `${layerScale.label}:`
          : unit === "stories" ? "stories mentioning each county:"
          : `${unit} located in each county:`));

      // `0` is not a step of the ramp -- it is the absence of data --
      // so it keeps its own chip and its own word.
      scale.appendChild(swatchItem(layerScale ? "no estimate" : "none", t.missing).item);
      if (layerScale && layerScale.unreliable) {
        scale.appendChild(
          swatchItem("too uncertain to shade", null, { swatch: "dd-swatch hatched" }).item);
      }

      const strip = document.createElement("span");
      strip.className = "dd-ramp-strip";
      // ONE SPECTRUM WITH A FEW MILESTONES. The bands are flush, so
      // the bar reads as a single scale rather than as ten categories
      // -- which is what the map is, a continuum cut into steps.
      //
      // A number under every block was the version that collided with
      // itself and told the reader far more than a key is for. Four
      // milestones sit where their value actually falls along the bar,
      // and every block still knows its own band on hover.
      // A layer's bands are worded in its own units; a story map's are
      // the counts above.
      const shownLabels = layerScale ? scaleLabels(layerScale, cuts, highest) : bandLabels;
      const dataLabels = shownLabels.slice(1);
      const blocks = document.createElement("span");
      blocks.className = "dd-ramp-blocks";
      dataLabels.forEach((label, i) => {
        const sw = document.createElement("span");
        sw.className = "dd-ramp-block";
        sw.style.background = ramp[i + 1];
        sw.title = layerScale ? label : `${label} ${unit}`;
        blocks.appendChild(sw);
      });

      // The marks: round numbers, placed where they actually fall.
      //
      // These used to be the raw quantile cuts -- 74, 142, 604 -- which
      // are an artefact of where the counties happened to land and mean
      // nothing to a reader. Rounded to 75 and 150 they are numbers
      // somebody can hold.
      //
      // THE BAR'S AXIS IS RANK, NOT VALUE, because the bands are
      // equal-count: each holds about a tenth of the counties, so the
      // tenth band spans 605 to 2,093 while the first spans 1 to 20.
      // A mark is therefore placed by finding the band its value falls
      // in and interpolating inside it, rather than by value across the
      // bar. That keeps every number true to the shade above it, which
      // is the only thing the key has to be right about.
      const marks = rampMarks(s);
      strip.append(blocks, marks);
      scale.appendChild(strip);
      legend.appendChild(scale);
    }
    if (beyond) {
      const note = document.createElement("span");
      note.className = "dd-beyond";
      note.textContent =
        byCategory
          ? `${beyond.toLocaleString()} newsroom${beyond === 1 ? "" : "s"} beyond the frame`
          : `${beyond.toLocaleString()} central${beyond === 1 ? "" : "s"} beyond the frame`;
      legend.appendChild(note);
    }
    return legend;
  }

  // The marks along the shading ramp: where its values fall, from the
  // first to the highest, with a logarithmic ladder between them for a
  // count scale and the middle cut for a Census one. Reads no config.
  function rampMarks(s) {
    const d3 = global.d3;
    const { layerScale, values, cuts, highest } = s;
    const marks = document.createElement("span");
    marks.className = "dd-ramp-marks";
    const edges = [layerScale ? (d3.min(values) || 0) : 0].concat(cuts, [highest]);
    const positionOf = (v) => {
      for (let i = 0; i < edges.length - 1; i += 1) {
        if (v <= edges[i + 1]) {
          const span = edges[i + 1] - edges[i];
          const within = span > 0 ? (v - edges[i]) / span : 0;
          return (i + within) / (edges.length - 1);
        }
      }
      return 1;
    };
    // 1, 2, 2.5, 5 and 7.5 times a power of ten: the numbers people
    // round to without being asked.
    const mark = (value, text, align) => {
      const m = document.createElement("span");
      m.className = "dd-ramp-mark";
      m.textContent = text;
      m.style.left = `${positionOf(value) * 100}%`;
      if (align) m.dataset.align = align;
      marks.appendChild(m);
    };
    // A LADDER OF ROUND NUMBERS -- 50, 250, 500, 1,000 -- rather
    // than the quantile cuts, which are an artefact of where the
    // counties happened to land and mean nothing to a reader.
    // 1, 2 and 5 times a power of ten: 2, 5, 10, 20, 50, 100, 200.
    // These are the numbers people round to without being asked.
    // 2.5 was in here and produced "3" on a small map, which is not
    // a round number at that scale -- it is just a number.
    const ladder = [];
    for (let power = 1; power <= highest; power *= 10) {
      [1, 2, 5].forEach((m) => {
        const v = Math.round(m * power);
        // `<=` so the top of a small scale can be its own last rung:
        // a map whose busiest county has 200 stories should end at
        // 200, not at 100.
        if (v > 1 && v <= highest) ladder.push(v);
      });
    }
    ladder.sort((a, b) => a - b);
    // Placed by rank, so several round numbers can land inside one
    // band and pile up. Kept only where they are far enough apart to
    // read -- a crowded key is worse than a sparse one.
    // Wide enough that four marks is the usual outcome. This is a
    // small key on the edge of a map, not an axis: three or four
    // round numbers and the two ends is all it has room to say.
    // Wide enough that three or four marks is the usual outcome.
    // This is a small key on the edge of a map, not an axis.
    const APART = 0.2;
    // THE END MARK IS NOT AT 1.0. It sits where its own round value
    // falls -- 1,000 lands at 0.93 on the March map -- so measuring
    // the gap against the end of the BAR let the last interior mark
    // sit 0.19 away from it and the two labels ran together: "250"
    // and "1,000" rendered as "250,000".
    // THE END MARK HAS TO MEAN THE END. The largest round number
    // below the maximum can be far below it -- on a map peaking at
    // 2,093 the ladder offers 2,000, which is fine, but one peaking
    // at 12 offers 10 and one peaking at 190 offers 100, which
    // labels the darkest shade at half what it holds. Where the
    // nearest rung is not close, the maximum speaks for itself.
    const rung = ladder.filter((v) => v <= highest).pop() || highest;
    const topValue = rung >= highest * 0.6 ? rung : highest;
    const topAt = positionOf(topValue);
    if (layerScale) {
      // A measure's key: its low end, a middle cut and its top, in
      // the measure's own units. The ladder of round story counts
      // below means nothing on a percent or a dollar scale.
      const lowest = d3.min(values) || 0;
      mark(lowest, fmtValue(lowest, layerScale.format), "start");
      const midCut = cuts[Math.floor(cuts.length / 2)];
      if (midCut != null && positionOf(midCut) > APART && 1 - positionOf(midCut) > APART) {
        mark(midCut, fmtValue(midCut, layerScale.format));
      }
      mark(highest, fmtValue(highest, layerScale.format), "end");
    } else {
    let lastAt = 0;
    mark(1, "1", "start");
    ladder.forEach((v) => {
      const at = positionOf(v);
      if (v < topValue && at - lastAt >= APART && topAt - at >= APART) {
        lastAt = at;
        mark(v, v.toLocaleString());
      }
    });
    mark(topValue, topValue.toLocaleString(), "end");
    }
    return marks;
  }

  // Two half-ramps meeting at the neutral midpoint (odd n keeps it center).
  function divergingRamp(low, mid, high, n) {
    const half = Math.floor(n / 2) + 1;
    const a = quantizeRamp(low, mid, half);
    const b = quantizeRamp(mid, high, half);
    return [...a, ...b.slice(1)];
  }

  function mount(el, config, rows, opts) {
    // What a redraw keeps. `state` is the renderer's memory across
    // redraws (the layered map's chosen layer and newsrooms toggle);
    // `mode` is whether the page has replaced the chart with its table,
    // in which case a resize or a theme change must leave the table --
    // and the way back from it -- where they are.
    const state = {};
    let mode = "chart";
    const draw = () => {
      if (mode === "table") return;
      render(el, config, rows, { ...(opts || {}), state });
    };
    draw();
    const media = matchMedia("(prefers-color-scheme: dark)");
    media.addEventListener("change", draw);
    // The site's own toggle stamps data-theme on <html>
    // (datadesk-theme.js); the media query does not see it.
    const stamps = new MutationObserver(draw);
    stamps.observe(document.documentElement, {
      attributes: true, attributeFilter: ["data-theme"],
    });
    // The observer must measure what the renderer measures, or a pane that
    // widens redraws at a width the chart does not use.
    let width = roomFor(el);
    // One redraw per frame, not one per observation: dragging a pane
    // through 600px fired about 25 redraws, each a full map.
    let frame = 0;
    const sizes = new ResizeObserver(() => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        const room = roomFor(el);
        if (Math.abs(room - width) > 24) { width = room; draw(); }
      });
    });
    sizes.observe(el);
    return {
      redraw() { mode = "chart"; draw(); },
      // The page draws its table through here so a redraw knows to
      // leave it alone; `show` is the page's own renderTable call.
      table(show) { mode = "table"; show(); },
      destroy() {
        if (frame) cancelAnimationFrame(frame);
        media.removeEventListener("change", draw);
        stamps.disconnect();
        sizes.disconnect();
      },
    };
  }

  // Reached by the test harness only. The colour decisions are the part
  // worth asserting on and the part a screenshot cannot check: whether
  // five ordered levels come out as a progression or as five unrelated
  // hues is a fact about these functions, not about the page.
  global.DatadeskChart = {
    render, mount, renderTable, viewsMoreData,
    __test: { renamedRows, taxonomy, sharesOfTotal, taxonomyOrder, civicBand, coverageTone, breadthScale, pathPoints, scaledHex, civicPalette, scaleColors, colorScale, theme, THEMES, quantizeRamp, sankeyGraph, ownerSankeyGraph, ownerSankeyKey, ownerSankeyLayout, ownerSankeyDividers, orderRows, stackRows, newsroomColours, newsroomRing, storyMapLegend, spreadCoincident, spreadPoints, featuresOf, framedBy, FONT, fmtValue, scaleLabels, esc, tipRow, tipHead, fetchJSON, unavailable, undrawable, uid, layerState, paintedValues, storyMapBands, cellLink, cellText, proseColumns, usDate, dateColumns, listItems, listColumns, columnsOf, swatchLegend, swatchItem, legend, svgRoot, panelHead, besidePager, viewsMoreData },
  };
})(window);
