// Solid-colour stroke through an ActionManager `set` on layerEffects, keyed by char IDs.

function applyStroke(p) {
    var color = new ActionDescriptor();
    color.putDouble(charId("Rd  "), p.color[0]);
    color.putDouble(charId("Grn "), p.color[1]);
    color.putDouble(charId("Bl  "), p.color[2]);

    var positions = {outside: "OutF", inside: "InsF", center: "CtrF"};
    var stroke = new ActionDescriptor();
    stroke.putBoolean(charId("enab"), true);
    stroke.putEnumerated(charId("Styl"), charId("FStl"), charId(positions[p.position]));
    stroke.putEnumerated(charId("PntT"), charId("FrFl"), charId("SClr"));
    stroke.putEnumerated(charId("Md  "), charId("BlnM"), s(p.mode));
    stroke.putUnitDouble(charId("Opct"), charId("#Prc"), p.opacity);
    stroke.putUnitDouble(charId("Sz  "), charId("#Pxl"), p.size);
    stroke.putObject(charId("Clr "), charId("RGBC"), color);

    var effects = new ActionDescriptor();
    effects.putUnitDouble(charId("Scl "), charId("#Prc"), 100);
    effects.putObject(charId("FrFX"), charId("FrFX"), stroke);

    var target = new ActionReference();
    target.putProperty(charId("Prpr"), charId("Lefx"));
    target.putEnumerated(charId("Lyr "), charId("Ordn"), charId("Trgt"));
    var command = new ActionDescriptor();
    command.putReference(charId("null"), target);
    command.putObject(charId("T   "), charId("Lefx"), effects);
    executeAction(charId("setd"), command, DialogModes.NO);
}
