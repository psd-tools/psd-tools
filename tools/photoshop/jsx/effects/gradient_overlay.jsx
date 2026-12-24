// Gradient overlay through an ActionManager `set` on layerEffects; the ramp is in gradient.jsx.

APPLY.gradient_overlay = function (effects, p) {
    var overlay = new ActionDescriptor();
    overlay.putBoolean(charId("enab"), true);
    overlay.putEnumerated(charId("Md  "), charId("BlnM"), s(p.mode));
    overlay.putUnitDouble(charId("Opct"), charId("#Prc"), p.opacity);
    putGradientFields(overlay, p, charId("gs99"));
    var offset = new ActionDescriptor();
    offset.putUnitDouble(charId("Hrzn"), charId("#Prc"), p.offset[0]);
    offset.putUnitDouble(charId("Vrtc"), charId("#Prc"), p.offset[1]);
    overlay.putObject(charId("Ofst"), charId("Pnt "), offset);
    effects.putObject(charId("GrFl"), charId("GrFl"), overlay);
};
