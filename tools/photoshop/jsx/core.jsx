// Shared ExtendScript helpers. Concatenated inside one function by runner.py.
// ES3 only: no JSON, let/const, Array.map/forEach/indexOf or trailing commas.

// Each effects/*.jsx file registers its drawing function here under its spec key.
var APPLY = {};

function s(id) {
    return stringIDToTypeID(id);
}

function charId(id) {
    return charIDToTypeID(id);
}

function solidColor(rgb) {
    var c = new SolidColor();
    c.rgb.red = rgb[0];
    c.rgb.green = rgb[1];
    c.rgb.blue = rgb[2];
    return c;
}

function px(value) {
    return new UnitValue(value, "px");
}

function selectRect(doc, rect) {
    var corners = [
        [rect[0], rect[1]],
        [rect[2], rect[1]],
        [rect[2], rect[3]],
        [rect[0], rect[3]]
    ];
    doc.selection.select(corners);
}

var ELLIPSE_POINTS = 96;

// An ellipse is a polygon inscribed in `rect`.
function selectEllipse(doc, rect) {
    var cx = (rect[0] + rect[2]) / 2;
    var cy = (rect[1] + rect[3]) / 2;
    var rx = (rect[2] - rect[0]) / 2;
    var ry = (rect[3] - rect[1]) / 2;
    var pts = [];
    for (var i = 0; i < ELLIPSE_POINTS; i++) {
        var t = 2 * Math.PI * i / ELLIPSE_POINTS;
        pts.push([cx + rx * Math.cos(t), cy + ry * Math.sin(t)]);
    }
    doc.selection.select(pts);
}

// `alpha` is a percent of paint laid down; `feather` softens the selection edge.
function fillRect(doc, rect, rgb, alpha, feather, shape) {
    if (shape === "ellipse") {
        selectEllipse(doc, rect);
    } else {
        selectRect(doc, rect);
    }
    if (feather > 0) {
        doc.selection.feather(px(feather));
    }
    doc.selection.fill(solidColor(rgb), ColorBlendMode.NORMAL, alpha);
    doc.selection.deselect();
}

function savePsd(doc, path) {
    doc.saveAs(new File(path), new PhotoshopSaveOptions(), true, Extension.LOWERCASE);
}
