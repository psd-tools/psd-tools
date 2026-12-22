// Pattern overlay through an ActionManager `set` on layerEffects; the pattern is a shipped preset.

APPLY.pattern_overlay = function (effects, p) {
    var overlay = new ActionDescriptor();
    overlay.putBoolean(charId("enab"), true);
    overlay.putEnumerated(charId("Md  "), charId("BlnM"), s(p.mode));
    overlay.putUnitDouble(charId("Opct"), charId("#Prc"), p.opacity);
    var pattern = new ActionDescriptor();
    pattern.putString(charId("Nm  "), p.pattern.name);
    pattern.putString(charId("Idnt"), p.pattern.id);
    overlay.putObject(charId("Ptrn"), charId("Ptrn"), pattern);
    overlay.putUnitDouble(charId("Scl "), charId("#Prc"), p.scale);
    overlay.putUnitDouble(charId("Angl"), charId("#Ang"), p.angle);
    overlay.putBoolean(charId("Algn"), p.align);
    var phase = new ActionDescriptor();
    phase.putDouble(charId("Hrzn"), p.phase[0]);
    phase.putDouble(charId("Vrtc"), p.phase[1]);
    overlay.putObject(stringIDToTypeID("phase"), charId("Pnt "), phase);
    effects.putObject(stringIDToTypeID("patternFill"), stringIDToTypeID("patternFill"), overlay);
};
