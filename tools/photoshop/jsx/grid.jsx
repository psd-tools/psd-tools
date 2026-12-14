// Build one document from a resolved spec and save it. Returns a log; a line
// starting with ERR is a failure.

// A child's shadow is applied before it moves into the group, then the group's.
function drawGroup(doc, c) {
    var layers = [];
    for (var i = 0; i < c.children.length; i++) {
        layers.push(drawCase(doc, c.children[i]));
    }
    var group = doc.layerSets.add();
    group.name = c.name;
    for (var j = 0; j < layers.length; j++) {
        layers[j].move(group, ElementPlacement.INSIDE);
    }
    group.blendMode = c.blend_mode === "passThrough" ? BlendMode.PASSTHROUGH : BlendMode.NORMAL;
    doc.activeLayer = group;
    if (c.drop_shadow) {
        applyDropShadow(c.drop_shadow);
    }
    group.opacity = c.opacity;
}

function drawCase(doc, c) {
    if (c.kind === "group") {
        return drawGroup(doc, c);
    }
    var layer = doc.artLayers.add();
    layer.name = c.name;
    fillRect(doc, c.rect, c.color, c.alpha, c.feather, c.shape);
    if (c.drop_shadow) {
        applyDropShadow(c.drop_shadow);
    }
    if (c.outer_glow) {
        applyOuterGlow(c.outer_glow);
    }
    if (c.stroke) {
        applyStroke(c.stroke);
    }
    layer.opacity = c.opacity;
    layer.fillOpacity = c.fill;
    return layer;
}

function main(SPEC, OUT) {
    var log = [];
    var dialogs = app.displayDialogs;
    var units = app.preferences.rulerUnits;
    app.displayDialogs = DialogModes.NO;
    app.preferences.rulerUnits = Units.PIXELS;
    var doc = null;
    try {
        log.push("VERSION " + app.version);
        if (app.documents.length > 0) {
            throw new Error("close the open documents first; they are not saved");
        }
        doc = app.documents.add(
            px(SPEC.canvas[0]), px(SPEC.canvas[1]), 72, SPEC.name,
            NewDocumentMode.RGB, DocumentFill.WHITE
        );
        for (var b = 0; b < SPEC.backdrop.length; b++) {
            fillRect(doc, SPEC.backdrop[b].rect, SPEC.backdrop[b].color, 100, 0, "rect");
        }
        for (var i = 0; i < SPEC.cases.length; i++) {
            try {
                drawCase(doc, SPEC.cases[i]);
                log.push("OK " + SPEC.cases[i].name);
            } catch (e) {
                log.push("ERR " + SPEC.cases[i].name + ": " + e);
            }
        }
        savePsd(doc, OUT);
        log.push("SAVED " + OUT);
    } catch (e) {
        log.push("ERR " + e);
    } finally {
        try {
            if (doc) {
                doc.close(SaveOptions.DONOTSAVECHANGES);
            }
        } catch (e) {
            log.push("ERR closing: " + e);
        }
        app.displayDialogs = dialogs;
        app.preferences.rulerUnits = units;
    }
    return log.join("\n");
}
