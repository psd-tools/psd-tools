// Outer glow through an ActionManager `set` on layerEffects, keyed by char IDs.

APPLY.outer_glow = function (effects, p) {
    var color = new ActionDescriptor();
    color.putDouble(charId("Rd  "), p.color[0]);
    color.putDouble(charId("Grn "), p.color[1]);
    color.putDouble(charId("Bl  "), p.color[2]);

    var glow = new ActionDescriptor();
    glow.putBoolean(charId("enab"), true);
    glow.putEnumerated(charId("Md  "), charId("BlnM"), s(p.mode));
    glow.putObject(charId("Clr "), charId("RGBC"), color);
    glow.putUnitDouble(charId("Opct"), charId("#Prc"), p.opacity);
    glow.putEnumerated(charId("GlwT"), charId("BETE"), charId(p.technique === "precise" ? "PrBL" : "SfBL"));
    glow.putUnitDouble(charId("Ckmt"), charId("#Prc"), p.spread);
    glow.putUnitDouble(charId("blur"), charId("#Pxl"), p.size);
    glow.putUnitDouble(charId("Nose"), charId("#Prc"), p.noise);
    glow.putUnitDouble(charId("ShdN"), charId("#Prc"), 0);
    glow.putBoolean(charId("AntA"), false);
    glow.putUnitDouble(charId("Inpr"), charId("#Prc"), p.range);
    effects.putObject(charId("OrGl"), charId("OrGl"), glow);
};
