// Stroke through an ActionManager `set` on layerEffects, keyed by char IDs.
// Fill is a solid colour, a two-stop gradient (see gradient.jsx) or a shipped pattern preset.

APPLY.stroke = function (effects, p) {
    var positions = {outside: "OutF", inside: "InsF", center: "CtrF"};
    var stroke = new ActionDescriptor();
    stroke.putBoolean(charId("enab"), true);
    stroke.putEnumerated(charId("Styl"), charId("FStl"), charId(positions[p.position]));
    stroke.putEnumerated(charId("Md  "), charId("BlnM"), s(p.mode));
    stroke.putUnitDouble(charId("Opct"), charId("#Prc"), p.opacity);
    stroke.putUnitDouble(charId("Sz  "), charId("#Pxl"), p.size);
    stroke.putBoolean(stringIDToTypeID("overprint"), false);
    if (p.fill === "gradient") {
        stroke.putEnumerated(charId("PntT"), charId("FrFl"), charId("GrFl"));
        putGradientFields(stroke, p, stringIDToTypeID("gradientsInterpolationMethod"));
    } else if (p.fill === "pattern") {
        var pattern = new ActionDescriptor();
        pattern.putString(charId("Nm  "), p.pattern.name);
        pattern.putString(charId("Idnt"), p.pattern.id);
        stroke.putEnumerated(charId("PntT"), charId("FrFl"), charId("Ptrn"));
        stroke.putObject(charId("Ptrn"), charId("Ptrn"), pattern);
        stroke.putUnitDouble(charId("Scl "), charId("#Prc"), p.scale);
        stroke.putBoolean(charId("Lnkd"), p.align);
    } else {
        stroke.putEnumerated(charId("PntT"), charId("FrFl"), charId("SClr"));
        stroke.putObject(charId("Clr "), charId("RGBC"), rgbDescriptor(p.color));
    }
    effects.putObject(charId("FrFX"), charId("FrFX"), stroke);
};
