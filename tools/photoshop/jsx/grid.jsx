// Build one document from a resolved spec and save it. Returns a log; a line
// starting with ERR is a failure.

// Index of the patterns among the preset manager's kinds.
var PATTERN_KIND = 4;

// A child's shadow is applied before it moves into the group, then the group's.
// One `set` carries every effect: a later `set` would replace the earlier ones.
function applyEffects(c) {
    var effects = new ActionDescriptor();
    var any = false;
    for (var key in APPLY) {
        if (c[key]) {
            APPLY[key](effects, c[key]);
            any = true;
        }
    }
    if (!any) {
        return;
    }
    effects.putUnitDouble(charId("Scl "), charId("#Prc"), 100);
    var target = new ActionReference();
    target.putProperty(charId("Prpr"), charId("Lefx"));
    target.putEnumerated(charId("Lyr "), charId("Ordn"), charId("Trgt"));
    var command = new ActionDescriptor();
    command.putReference(charId("null"), target);
    command.putObject(charId("T   "), charId("Lefx"), effects);
    executeAction(charId("setd"), command, DialogModes.NO);
}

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
    applyEffects(c);
    group.opacity = c.opacity;
}

function drawCase(doc, c) {
    if (c.kind === "group") {
        return drawGroup(doc, c);
    }
    var layer = doc.artLayers.add();
    layer.name = c.name;
    if (!c.empty) {
        fillRect(doc, c.draw_rect || c.rect, c.color, c.alpha, c.feather, c.shape);
    }
    applyEffects(c);
    // Moved after the effects, as a user would: a linked pattern follows the move.
    if (c.translate && (c.translate[0] !== 0 || c.translate[1] !== 0)) {
        layer.translate(px(c.translate[0]), px(c.translate[1]));
    }
    layer.opacity = c.opacity;
    layer.fillOpacity = c.fill;
    return layer;
}

// Names of the loaded patterns: the preset manager lists them by name only.
function loadedPatternNames() {
    var target = new ActionReference();
    target.putProperty(s("property"), s("presetManager"));
    target.putEnumerated(s("application"), s("ordinal"), s("targetEnum"));
    var kinds = executeActionGet(target).getList(s("presetManager"));
    var names = kinds.getObjectValue(PATTERN_KIND).getList(s("name"));
    var found = [];
    for (var i = 0; i < names.count; i++) {
        found.push(names.getString(i));
    }
    return found;
}

// Photoshop keeps a solid fill for a pattern id that is not loaded, so refuse up front.
// Only names are listed, so a same-named custom preset passes; verify.py then catches
// the solid fill. The error lists what was read, which shows a wrong preset kind.
function checkPatterns(cases) {
    var loaded = null;
    for (var i = 0; i < cases.length; i++) {
        var c = cases[i];
        if (c.children) {
            checkPatterns(c.children);
        }
        if (!c.stroke || c.stroke.fill !== "pattern") {
            continue;
        }
        loaded = loaded || loadedPatternNames();
        var wanted = c.stroke.pattern.name;
        var present = false;
        for (var j = 0; j < loaded.length; j++) {
            present = present || loaded[j] === wanted;
        }
        if (!present) {
            throw new Error(
                "pattern '" + wanted + "' is not loaded in Photoshop's Patterns panel; found "
                + loaded.slice(0, 5).join(", ")
            );
        }
    }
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
        checkPatterns(SPEC.cases);
        doc = app.documents.add(
            px(SPEC.canvas[0]), px(SPEC.canvas[1]), 72, SPEC.name,
            NewDocumentMode.RGB,
            SPEC.backdrop.length > 0 ? DocumentFill.WHITE : DocumentFill.TRANSPARENT
        );
        // A transparent document starts with an empty layer; it goes once the cases exist.
        var seed = SPEC.backdrop.length > 0 ? null : doc.activeLayer;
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
        if (seed) {
            seed.remove();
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
