// Drop shadow through an ActionManager `set` on layerEffects.

function applyDropShadow(p) {
    var color = new ActionDescriptor();
    color.putDouble(s("red"), p.color[0]);
    color.putDouble(s("grain"), p.color[1]);
    color.putDouble(s("blue"), p.color[2]);

    var contour = new ActionDescriptor();
    contour.putString(s("name"), "Linear");

    var shadow = new ActionDescriptor();
    shadow.putBoolean(s("enabled"), true);
    shadow.putBoolean(s("present"), true);
    shadow.putBoolean(s("showInDialog"), true);
    shadow.putEnumerated(s("mode"), s("blendMode"), s(p.mode));
    shadow.putObject(s("color"), s("RGBColor"), color);
    shadow.putUnitDouble(s("opacity"), s("percentUnit"), p.opacity);
    shadow.putBoolean(s("useGlobalAngle"), false);
    shadow.putUnitDouble(s("localLightingAngle"), s("angleUnit"), p.angle);
    shadow.putUnitDouble(s("distance"), s("pixelsUnit"), p.distance);
    shadow.putUnitDouble(s("chokeMatte"), s("percentUnit"), p.spread);
    shadow.putUnitDouble(s("blur"), s("pixelsUnit"), p.size);
    shadow.putUnitDouble(s("noise"), s("percentUnit"), p.noise);
    shadow.putBoolean(s("antiAlias"), false);
    shadow.putObject(s("transferSpec"), s("shapeCurveType"), contour);
    shadow.putBoolean(s("layerConceals"), p.knockout);

    var effects = new ActionDescriptor();
    effects.putUnitDouble(s("scale"), s("percentUnit"), 100);
    effects.putObject(s("dropShadow"), s("dropShadow"), shadow);

    var target = new ActionReference();
    target.putProperty(s("property"), s("layerEffects"));
    target.putEnumerated(s("layer"), s("ordinal"), s("targetEnum"));
    var command = new ActionDescriptor();
    command.putReference(s("target"), target);
    command.putObject(s("to"), s("layerEffects"), effects);
    executeAction(s("set"), command, DialogModes.NO);
}
