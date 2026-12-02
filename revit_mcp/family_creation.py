# -*- coding: UTF-8 -*-
"""
Family Creation Module for Revit MCP
Authors NEW loadable families (.rfa) from scratch, with optional parametric
dimensions that actually flex (dimensions labeled to family parameters).

This is the hard case that most Revit MCP servers do not cover. The approach:
    1. Open a new family document from a .rft template (Generic Model, metric).
    2. Draw a rectangular extrusion on a work plane.
    3. Add family parameters (Width / Depth / Height) in metric length units.
    4. Create dimensions between the extrusion's reference geometry and LABEL
       them with the parameters, so changing a parameter flexes the geometry.
    5. Flex-test the parameters, then save the .rfa and optionally load it into
       the active project document.

Units: all incoming dimensions are MILLIMETRES (metric). Revit's internal
length unit is decimal feet, so every mm value is converted on the way in.

NOTE: Family authoring via the API is finicky. The two classic failure points
are (a) NewExtrusion throwing a managed exception (bad sketch plane / open or
non-coplanar curve loop) and (b) labeling a dimension that is not valid. Both
are guarded and reported verbosely so failures are debuggable from the client.
"""

from pyrevit import routes, revit, DB
import os
import json
import traceback
import logging

logger = logging.getLogger(__name__)

# --- Unit helpers -----------------------------------------------------------

MM_PER_FOOT = 304.8


def mm_to_ft(value_mm):
    """Convert a millimetre value to Revit internal units (decimal feet)."""
    return float(value_mm) / MM_PER_FOOT


def _length_type_id():
    """Return the ForgeTypeId / parameter type to use for a length parameter.

    Revit 2022+ uses ForgeTypeId (SpecTypeId). Older API used ParameterType.
    We try the modern path first and fall back for safety.
    """
    try:
        # Revit 2022+ : SpecTypeId.Length
        return DB.SpecTypeId.Length
    except Exception:
        # Legacy fallback
        return DB.ParameterType.Length


def _find_family_template(app, preferred_names):
    """Locate a .rft family template on disk.

    Revit's family templates live under the Family Templates path exposed by
    the Application. We look for a metric Generic Model template first.

    Args:
        app: the Revit Application object
        preferred_names: ordered list of filename fragments to prefer

    Returns:
        str: absolute path to a .rft file, or None if nothing was found.
    """
    search_roots = []

    # Application-reported family template path (most reliable)
    try:
        tpath = app.FamilyTemplatePath
        if tpath and os.path.isdir(tpath):
            search_roots.append(tpath)
    except Exception as e:
        logger.warning("Could not read FamilyTemplatePath: {}".format(str(e)))

    # Common fallback locations
    version = None
    try:
        version = app.VersionNumber  # e.g. "2026"
    except Exception:
        version = "2026"

    for base in [
        r"C:\ProgramData\Autodesk\RVT {}\Family Templates".format(version),
        r"C:\ProgramData\Autodesk\RVT {}\Family Templates\English".format(version),
        r"C:\ProgramData\Autodesk\RVT {}\Family Templates\English-Imperial".format(version),
        r"C:\ProgramData\Autodesk\RVT {}\Family Templates\English_I".format(version),
    ]:
        if os.path.isdir(base):
            search_roots.append(base)

    # Walk each root looking for the preferred template names
    found = []
    for root in search_roots:
        try:
            for dirpath, _dirnames, filenames in os.walk(root):
                for fn in filenames:
                    if fn.lower().endswith(".rft"):
                        found.append(os.path.join(dirpath, fn))
        except Exception:
            continue

    if not found:
        return None

    # Prefer a metric generic model template by name
    lowered = [(p, os.path.basename(p).lower()) for p in found]
    for frag in preferred_names:
        for path, name in lowered:
            if frag in name:
                return path

    # Otherwise return the first .rft we found
    return found[0]


def _get_app(doc):
    """Return the Revit Application object.

    The pyRevit Routes handler receives `doc` (the active document), and
    `doc.Application` is the reliable way to reach the Application. The
    `__revit__` global is NOT guaranteed to exist in the Routes execution
    context — relying on it raises NameError on the first line and makes the
    whole route fail with an opaque/blank error. Prefer doc.Application and
    only fall back to __revit__ if doc is unavailable.
    """
    if doc is not None:
        return doc.Application
    try:
        return __revit__.Application  # noqa: F821
    except Exception:
        raise RuntimeError("No active document and __revit__ is unavailable")


def register_family_creation_routes(api):
    """Register all family-authoring routes with the API."""

    @api.route("/list_family_templates/", methods=["GET"])
    def list_family_templates(doc):
        """List .rft family templates available on this machine.

        Useful for discovering what template names exist before authoring a
        family, since template availability varies by install/locale.
        """
        try:
            app = _get_app(doc)
            path = None
            try:
                path = app.FamilyTemplatePath
            except Exception:
                path = None

            templates = []
            roots = [path] if path and os.path.isdir(path) else []
            version = "2026"
            try:
                version = app.VersionNumber
            except Exception:
                pass
            roots.append(r"C:\ProgramData\Autodesk\RVT {}\Family Templates".format(version))

            seen = set()
            for root in roots:
                if not root or not os.path.isdir(root):
                    continue
                for dirpath, _dn, filenames in os.walk(root):
                    for fn in filenames:
                        if fn.lower().endswith(".rft"):
                            full = os.path.join(dirpath, fn)
                            if full not in seen:
                                seen.add(full)
                                templates.append(full)

            return routes.make_response(
                data={
                    "status": "success",
                    "family_template_path": path,
                    "count": len(templates),
                    "templates": sorted(templates)[:200],
                }
            )
        except Exception as e:
            logger.error("list_family_templates failed: {}".format(str(e)))
            return routes.make_response(
                data={"error": str(e), "traceback": traceback.format_exc()},
                status=500,
            )

    @api.route("/create_parametric_box/", methods=["POST"])
    def create_parametric_box(doc, request):
        """Author a NEW parametric box family (Generic Model, metric).

        Creates a rectangular extrusion whose Width, Depth and Height are driven
        by labeled family parameters, so the geometry flexes when the parameter
        values change. Saves the .rfa to disk and optionally loads it into the
        active project.

        Expected request data (all dimensions in MILLIMETRES):
        {
            "family_name": "MCP_Parametric_Box",
            "width": 600,
            "depth": 400,
            "height": 900,
            "save_path": "C:\\\\Temp\\\\MCP_Parametric_Box.rfa",
            "load_into_project": true,
            "parametric": true
        }
        """
        try:
            app = _get_app(doc)

            # ---- Parse + validate request -------------------------------
            if not request or not request.data:
                return routes.make_response(
                    data={"error": "No data provided"}, status=400
                )
            data = json.loads(request.data) if isinstance(request.data, str) else request.data
            if not isinstance(data, dict):
                return routes.make_response(
                    data={"error": "Invalid data format - expected JSON object"},
                    status=400,
                )

            family_name = data.get("family_name", "MCP_Parametric_Box")
            width_mm = float(data.get("width", 600))
            depth_mm = float(data.get("depth", 400))
            height_mm = float(data.get("height", 900))
            parametric = bool(data.get("parametric", True))
            load_into_project = bool(data.get("load_into_project", True))
            save_path = data.get("save_path")

            for label, val in (("width", width_mm), ("depth", depth_mm), ("height", height_mm)):
                if val <= 0:
                    return routes.make_response(
                        data={"error": "{} must be greater than 0".format(label)},
                        status=400,
                    )

            if not save_path:
                save_path = os.path.join(
                    os.environ.get("TEMP", r"C:\Temp"), "{}.rfa".format(family_name)
                )
            save_dir = os.path.dirname(save_path)
            if save_dir and not os.path.isdir(save_dir):
                try:
                    os.makedirs(save_dir)
                except Exception as mkerr:
                    return routes.make_response(
                        data={"error": "Cannot create save dir {}: {}".format(save_dir, str(mkerr))},
                        status=400,
                    )

            # ---- Locate a metric Generic Model template -----------------
            template = _find_family_template(
                app,
                preferred_names=[
                    "metric generic model",
                    "generic model",
                    "generic",
                ],
            )
            if not template:
                return routes.make_response(
                    data={
                        "error": "No family template (.rft) found. Call "
                        "/list_family_templates/ to see what's installed, then "
                        "pass an explicit template path.",
                    },
                    status=404,
                )

            explicit_template = data.get("template_path")
            if explicit_template and os.path.isfile(explicit_template):
                template = explicit_template

            logger.info("Creating family '{}' from template: {}".format(family_name, template))

            # ---- Open a new family document -----------------------------
            fam_doc = app.NewFamilyDocument(template)
            if not fam_doc:
                return routes.make_response(
                    data={"error": "NewFamilyDocument returned None for template {}".format(template)},
                    status=500,
                )

            w = mm_to_ft(width_mm)
            d = mm_to_ft(depth_mm)
            h = mm_to_ft(height_mm)

            warnings = []
            created_params = []

            t = DB.Transaction(fam_doc, "Author parametric box via MCP")
            t.Start()
            try:
                fm = fam_doc.FamilyManager

                # ---- Build the rectangular profile on the XY plane ------
                # Centred on the origin so the extrusion flexes symmetrically.
                hx = w / 2.0
                hy = d / 2.0
                p0 = DB.XYZ(-hx, -hy, 0)
                p1 = DB.XYZ(hx, -hy, 0)
                p2 = DB.XYZ(hx, hy, 0)
                p3 = DB.XYZ(-hx, hy, 0)

                curves = DB.CurveArray()
                curves.Append(DB.Line.CreateBound(p0, p1))
                curves.Append(DB.Line.CreateBound(p1, p2))
                curves.Append(DB.Line.CreateBound(p2, p3))
                curves.Append(DB.Line.CreateBound(p3, p0))

                profile = DB.CurveArrArray()
                profile.Append(curves)

                # Sketch plane on the family's XY work plane (z = 0)
                origin = DB.XYZ(0, 0, 0)
                normal = DB.XYZ(0, 0, 1)
                plane = DB.Plane.CreateByNormalAndOrigin(normal, origin)
                sketch_plane = DB.SketchPlane.Create(fam_doc, plane)

                # Extrude upward by the height
                extrusion = fam_doc.FamilyCreate.NewExtrusion(
                    True, profile, sketch_plane, h
                )
                fam_doc.Regenerate()

                result = {
                    "status": "success",
                    "family_name": family_name,
                    "template_used": template,
                    "dimensions_mm": {
                        "width": width_mm,
                        "depth": depth_mm,
                        "height": height_mm,
                    },
                    "parametric": parametric,
                }

                # A brand-new family document created from a template has NO
                # family type yet. FamilyManager.Set() sets a value for the
                # CURRENT type, so without a type it throws "There is no current
                # type." Create one before adding/setting any parameters. This
                # is required even for non-parametric families so the .rfa is
                # valid and loadable.
                try:
                    if fm.CurrentType is None:
                        fm.NewType(family_name)
                except Exception as nte:
                    try:
                        fm.NewType(family_name)
                    except Exception as nte2:
                        warnings.append(
                            "NewType failed ({} / {}); parameter values may not set.".format(
                                str(nte), str(nte2)
                            )
                        )

                # ---- Add parameters + labeled dimensions ----------------
                if parametric:
                    length_spec = _length_type_id()
                    group = DB.GroupTypeId.Geometry if hasattr(DB, "GroupTypeId") else DB.BuiltInParameterGroup.PG_GEOMETRY

                    def add_len_param(name):
                        try:
                            p = fm.AddParameter(name, group, length_spec, False)
                            created_params.append(name)
                            return p
                        except Exception as pe:
                            warnings.append("AddParameter '{}' failed: {}".format(name, str(pe)))
                            return None

                    p_width = add_len_param("Width")
                    p_depth = add_len_param("Depth")
                    p_height = add_len_param("Height")

                    # Set default parameter values (internal units = feet)
                    for p, val in ((p_width, w), (p_depth, d), (p_height, h)):
                        if p is not None:
                            try:
                                fm.Set(p, val)
                            except Exception as se:
                                warnings.append("Set value failed for {}: {}".format(p.Definition.Name, str(se)))

                    # Dimension + label the extrusion height.
                    # The extrusion exposes top/bottom via its parameters; the
                    # most robust height driver is the extrusion's own
                    # EndOffset, associated with the Height parameter.
                    if p_height is not None:
                        try:
                            end_param = extrusion.get_Parameter(
                                DB.BuiltInParameter.EXTRUSION_END_PARAM
                            )
                            if end_param is not None:
                                fm.AssociateElementParameterToFamilyParameter(
                                    end_param, p_height
                                )
                            else:
                                warnings.append("Could not get extrusion END param to drive Height.")
                        except Exception as he:
                            warnings.append("Associating Height failed: {}".format(str(he)))

                    # Width/Depth driving requires labeled sketch dimensions,
                    # which need reference planes locked to the profile. That
                    # is attempted here but is the most fragile step; if it
                    # fails we keep the family valid and report a warning so
                    # the box is still usable (static W/D, flexing H).
                    try:
                        _label_plan_dimensions(
                            fam_doc, extrusion, fm, p_width, p_depth, hx, hy, warnings
                        )
                    except Exception as pde:
                        warnings.append(
                            "Plan (Width/Depth) labeling failed, geometry kept static in-plane: {}".format(str(pde))
                        )

                    result["parameters_created"] = created_params

                    # ---- Flex test ------------------------------------
                    # Change each parameter, regenerate, confirm no throw.
                    try:
                        flex = []
                        for p, base_val in ((p_width, w), (p_depth, d), (p_height, h)):
                            if p is None:
                                continue
                            fm.Set(p, base_val * 1.25)
                            fam_doc.Regenerate()
                            fm.Set(p, base_val)  # restore
                            fam_doc.Regenerate()
                            flex.append(p.Definition.Name)
                        result["flex_tested"] = flex
                    except Exception as fe:
                        warnings.append("Flex test raised: {}".format(str(fe)))

                t.Commit()
            except Exception as tx_error:
                if t.HasStarted() and not t.HasEnded():
                    t.RollBack()
                # Close the orphaned family doc so Revit isn't left with it open
                try:
                    fam_doc.Close(False)
                except Exception:
                    pass
                return routes.make_response(
                    data={
                        "error": "Family authoring failed: {}".format(str(tx_error)),
                        "traceback": traceback.format_exc(),
                        "hint": "NewExtrusion / parameter association is the usual "
                        "culprit. Check the template is a Generic Model .rft.",
                    },
                    status=500,
                )

            # ---- Save the .rfa ------------------------------------------
            try:
                save_opts = DB.SaveAsOptions()
                save_opts.OverwriteExistingFile = True
                fam_doc.SaveAs(save_path, save_opts)
                result["saved_to"] = save_path
            except Exception as save_err:
                warnings.append("SaveAs failed: {}".format(str(save_err)))
                result["saved_to"] = None

            # ---- Optionally load into the active project ----------------
            loaded = False
            if load_into_project and doc is not None:
                try:
                    class _LoadOpts(DB.IFamilyLoadOptions):
                        def OnFamilyFound(self, familyInUse, overwriteParameterValues):
                            overwriteParameterValues.Value = True
                            return True

                        def OnSharedFamilyFound(
                            self, sharedFamily, familyInUse, source, overwriteParameterValues
                        ):
                            source.Value = DB.FamilySource.Family
                            overwriteParameterValues.Value = True
                            return True

                    lt = DB.Transaction(doc, "Load MCP family into project")
                    lt.Start()
                    try:
                        loaded = fam_doc.LoadFamily(doc, _LoadOpts()) is not None
                        lt.Commit()
                    except Exception:
                        if lt.HasStarted() and not lt.HasEnded():
                            lt.RollBack()
                        raise
                except Exception as load_err:
                    warnings.append("LoadFamily into project failed: {}".format(str(load_err)))

            result["loaded_into_project"] = loaded

            # Close the family document (we have it saved on disk)
            try:
                fam_doc.Close(False)
            except Exception:
                pass

            if warnings:
                result["warnings"] = warnings

            return routes.make_response(data=result)

        except Exception as e:
            logger.error("create_parametric_box failed: {}".format(str(e)))
            return routes.make_response(
                data={"error": str(e), "traceback": traceback.format_exc()},
                status=500,
            )

    logger.info("Family creation routes registered successfully")


def _label_plan_dimensions(fam_doc, extrusion, fm, p_width, p_depth, hx, hy, warnings):
    """Attempt to create and label Width/Depth dimensions in the plan view.

    This locks the extrusion's side faces to reference planes dimensioned and
    labeled with the Width/Depth parameters. It is intentionally defensive:
    any failure appends a warning rather than aborting the whole family, so the
    box remains a valid (if partially static) family.

    This is the single most fragile part of API family authoring. It is kept
    separate so it can be iterated on without risking the core geometry.
    """
    # Find a plan view inside the family document to host the dimensions.
    plan_view = None
    try:
        views = DB.FilteredElementCollector(fam_doc).OfClass(DB.ViewPlan).ToElements()
        for v in views:
            if not v.IsTemplate:
                plan_view = v
                break
    except Exception as ve:
        warnings.append("Could not find a plan view for dimensioning: {}".format(str(ve)))
        return

    if plan_view is None:
        warnings.append("No plan view available; Width/Depth left static.")
        return

    # Grab the extrusion's planar faces to dimension between. We pick the two
    # faces whose normals point along +X/-X (width) and +Y/-Y (depth).
    try:
        opts = DB.Options()
        opts.ComputeReferences = True
        opts.View = plan_view
        geom = extrusion.get_Geometry(opts)
    except Exception as ge:
        warnings.append("Could not read extrusion geometry for refs: {}".format(str(ge)))
        return

    x_refs = []
    y_refs = []
    try:
        for gobj in geom:
            solid = gobj if isinstance(gobj, DB.Solid) else None
            if solid is None:
                continue
            for face in solid.Faces:
                try:
                    n = face.ComputeNormal(DB.UV(0.5, 0.5))
                except Exception:
                    continue
                if abs(abs(n.X) - 1.0) < 1e-6:
                    x_refs.append(face.Reference)
                elif abs(abs(n.Y) - 1.0) < 1e-6:
                    y_refs.append(face.Reference)
    except Exception as fe:
        warnings.append("Face reference extraction failed: {}".format(str(fe)))
        return

    # Width dimension: between the two X-normal faces, labeled with Width.
    if p_width is not None and len(x_refs) >= 2:
        try:
            ra = DB.ReferenceArray()
            ra.Append(x_refs[0])
            ra.Append(x_refs[1])
            line = DB.Line.CreateBound(DB.XYZ(-hx, 0, 0), DB.XYZ(hx, 0, 0))
            dim = fam_doc.FamilyCreate.NewDimension(plan_view, line, ra)
            dim.FamilyLabel = p_width
        except Exception as we:
            warnings.append("Width dimension/label failed: {}".format(str(we)))
    else:
        warnings.append("Not enough X-face references to label Width.")

    # Depth dimension: between the two Y-normal faces, labeled with Depth.
    if p_depth is not None and len(y_refs) >= 2:
        try:
            ra = DB.ReferenceArray()
            ra.Append(y_refs[0])
            ra.Append(y_refs[1])
            line = DB.Line.CreateBound(DB.XYZ(0, -hy, 0), DB.XYZ(0, hy, 0))
            dim = fam_doc.FamilyCreate.NewDimension(plan_view, line, ra)
            dim.FamilyLabel = p_depth
        except Exception as de:
            warnings.append("Depth dimension/label failed: {}".format(str(de)))
    else:
        warnings.append("Not enough Y-face references to label Depth.")
