// Shared by the effects that fill with a gradient: the ramp and its fields.

function rgbDescriptor(rgb) {
    var color = new ActionDescriptor();
    color.putDouble(charId("Rd  "), rgb[0]);
    color.putDouble(charId("Grn "), rgb[1]);
    color.putDouble(charId("Bl  "), rgb[2]);
    return color;
}

var GRADIENT_END = 4096;

function gradientStop(rgb, location) {
    var stop = new ActionDescriptor();
    stop.putObject(charId("Clr "), charId("RGBC"), rgbDescriptor(rgb));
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

function buildGradient(p) {
    var colors = new ActionList();
    for (var i = 0; i < p.gradient_colors.length; i++) {
        var location = Math.round(p.gradient_locations[i] / 100 * GRADIENT_END);
        colors.putObject(charId("Clrt"), gradientStop(p.gradient_colors[i], location));
    }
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

// `methodKey` is the type ID the effect stores its interpolation method under.
function putGradientFields(descriptor, p, methodKey) {
    descriptor.putObject(charId("Grad"), charId("Grdn"), buildGradient(p));
    descriptor.putUnitDouble(charId("Angl"), charId("#Ang"), p.angle);
    descriptor.putEnumerated(charId("Type"), charId("GrdT"), charId(GRADIENT_TYPES[p.gradient_style]));
    if (p.gradient_method !== null) {
        descriptor.putEnumerated(
            methodKey,
            stringIDToTypeID("gradientInterpolationMethodType"),
            charId(GRADIENT_METHODS[p.gradient_method])
        );
    }
    descriptor.putBoolean(charId("Rvrs"), p.reverse);
    descriptor.putBoolean(charId("Dthr"), false);
    descriptor.putUnitDouble(charId("Scl "), charId("#Prc"), p.scale);
    descriptor.putBoolean(charId("Algn"), p.align);
}
