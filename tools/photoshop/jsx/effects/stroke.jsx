// Stroke through an ActionManager `set` on layerEffects, keyed by char IDs.
// Fill is a solid colour, a two-stop gradient or a shipped pattern preset.

function strokeRgb(rgb) {
    var color = new ActionDescriptor();
    color.putDouble(charId("Rd  "), rgb[0]);
    color.putDouble(charId("Grn "), rgb[1]);
    color.putDouble(charId("Bl  "), rgb[2]);
    return color;
}

var GRADIENT_END = 4096;

function gradientStop(rgb, location) {
    var stop = new ActionDescriptor();
    stop.putObject(charId("Clr "), charId("RGBC"), strokeRgb(rgb));
    stop.putEnumerated(charId("Type"), charId("Clry"), charId("UsrS"));
    stop.putInteger(charId("Lctn"), location);
    stop.putInteger(charId("Mdpn"), 50);
    return stop;
}

function gradientOpacityStop(location) {
    var stop = new ActionDescriptor();
    stop.putUnitDouble(charId("Opct"), charId("#Prc"), 100);
    stop.putInteger(charId("Lctn"), location);
    stop.putInteger(charId("Mdpn"), 50);
    return stop;
}

function strokeGradient(p) {
    var colors = new ActionList();
    colors.putObject(charId("Clrt"), gradientStop(p.gradient_colors[0], 0));
    colors.putObject(charId("Clrt"), gradientStop(p.gradient_colors[1], GRADIENT_END));
    var alpha = new ActionList();
    alpha.putObject(charId("TrnS"), gradientOpacityStop(0));
    alpha.putObject(charId("TrnS"), gradientOpacityStop(GRADIENT_END));
    var gradient = new ActionDescriptor();
    gradient.putString(charId("Nm  "), "Custom");
    gradient.putEnumerated(charId("GrdF"), charId("GrdF"), charId("CstS"));
    gradient.putDouble(charId("Intr"), p.gradient_smoothness / 100 * GRADIENT_END);
    gradient.putList(charId("Clrs"), colors);
    gradient.putList(charId("Trns"), alpha);
    return gradient;
}

var GRADIENT_TYPES = {linear: "Lnr ", radial: "Rdl ", angle: "Angl", reflected: "Rflc", diamond: "Dmnd"};

var GRADIENT_METHODS = {classic: "Gcls", perceptual: "Perc", linear: "Lnr ", smooth: "Smoo"};

APPLY.stroke = function (effects, p) {
    var positions = {outside: "OutF", inside: "InsF", center: "CtrF"};
    var stroke = new ActionDescriptor();
    stroke.putBoolean(charId("enab"), true);
    stroke.putEnumerated(charId("Styl"), charId("FStl"), charId(positions[p.position]));
    stroke.putEnumerated(charId("Md  "), charId("BlnM"), s(p.mode));
    stroke.putUnitDouble(charId("Opct"), charId("#Prc"), p.opacity);
    stroke.putUnitDouble(charId("Sz  "), charId("#Pxl"), p.size);
    if (p.fill === "gradient") {
        stroke.putEnumerated(charId("PntT"), charId("FrFl"), charId("GrFl"));
        stroke.putObject(charId("Grad"), charId("Grdn"), strokeGradient(p));
        stroke.putUnitDouble(charId("Angl"), charId("#Ang"), p.angle);
        stroke.putEnumerated(charId("Type"), charId("GrdT"), charId(GRADIENT_TYPES[p.gradient_style]));
        if (p.gradient_method !== null) {
            stroke.putEnumerated(
                stringIDToTypeID("gradientsInterpolationMethod"),
                stringIDToTypeID("gradientInterpolationMethodType"),
                charId(GRADIENT_METHODS[p.gradient_method])
            );
        }
        stroke.putBoolean(charId("Rvrs"), p.reverse);
        stroke.putBoolean(charId("Dthr"), false);
        stroke.putUnitDouble(charId("Scl "), charId("#Prc"), p.scale);
        stroke.putBoolean(charId("Algn"), p.align);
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
        stroke.putObject(charId("Clr "), charId("RGBC"), strokeRgb(p.color));
    }
    effects.putObject(charId("FrFX"), charId("FrFX"), stroke);
};
