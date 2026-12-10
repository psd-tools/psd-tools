// Shared ExtendScript helpers. Concatenated inside one function by runner.py.
// ES3 only: no JSON, let/const, Array.map/forEach/indexOf or trailing commas.

function s(id) {
    return stringIDToTypeID(id);
}

function solidColor(rgb) {
    var c = new SolidColor();
    c.rgb.red = rgb[0];
    c.rgb.green = rgb[1];
    c.rgb.blue = rgb[2];
    return c;
}

function closeAll() {
    while (app.documents.length > 0) {
        app.activeDocument.close(SaveOptions.DONOTSAVECHANGES);
    }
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

function fillRect(doc, rect, rgb) {
    selectRect(doc, rect);
    doc.selection.fill(solidColor(rgb));
    doc.selection.deselect();
}

function savePsd(doc, path) {
    doc.saveAs(new File(path), new PhotoshopSaveOptions(), true, Extension.LOWERCASE);
}
