# -*- coding: UTF-8 -*-
"""
Family Creation Module for Revit MCP
Authors NEW loadable families (.rfa) from scratch.

create_parametric_box builds the family in separate steps. Each step runs in
its own transaction with a failure collector, so Revit never opens a dialog
and a failed optional step is rolled back on its own:

    1. core        family type + box extrusion (required)
    2. height      Height parameter drives the extrusion end
    3. width_depth reference planes locked to the box sides, labeled
                   Width/Depth dimensions between them
    4. centering   EQ dimensions so the box grows evenly around its origin

Every parametric step ends with a flex check: it sets the parameter to 125 %,
measures the box, and restores the value. A step only counts as working if
the measured size actually changed. After the steps, the .rfa is saved and
loaded into the open project.

Units: all incoming dimensions are MILLIMETRES. Revit works in decimal feet.
IronPython 2.7 compatible (no f-strings).
"""

from pyrevit import routes, revit, DB
from .family_helpers import (
    TOOL_VERSION,
    mm_to_ft,
    ft_to_mm,
    collect_template_paths,
    pick_generic_model_template,
    generic_model_candidates,
    is_conceptual_template,
)
from .revit_failures import attach_failure_collector
import os
import json
import traceback
import logging

logger = logging.getLogger(__name__)

_FLEX_FACTOR = 1.25
_TOLERANCE_FT = 0.001  # about 0.3 mm
_SIDES = ("left", "right", "front", "back")


# --- Small helpers ----------------------------------------------------------


def _get_app(doc):
    """Return the Revit Application object from the route's document."""
    if doc is not None:
        return doc.Application
    try:
        return __revit__.Application  # noqa: F821
    except Exception:
        raise RuntimeError("No active document and __revit__ is unavailable")


def _template_roots(app):
    """Folders to search for .rft templates, most specific first."""
    roots = []
    try:
        if app.FamilyTemplatePath:
            roots.append(app.FamilyTemplatePath)
    except Exception:
        pass
    version = "2026"
    try:
        version = app.VersionNumber
    except Exception:
        pass
    roots.append(r"C:\ProgramData\Autodesk\RVT {}\Family Templates".format(version))
    return roots


def _parse_request(request):
    """Return the JSON body as a dict, or None if it is missing or invalid."""
    if not request or not request.data:
        return None
    data = json.loads(request.data) if isinstance(request.data, str) else request.data
    return data if isinstance(data, dict) else None


def _safe_file_name(name):
    for ch in '\\/:*?"<>|':
        name = name.replace(ch, "_")
    return name.strip() or "MCP_Family"


def _error(message, status, **extra):
    data = {"status": "error", "error": message, "tool_version": TOOL_VERSION}
    data.update(extra)
    return routes.make_response(data=data, status=status)


def _run_stage(fam_doc, name, step, stages):
    """Run step() in its own transaction on fam_doc. Never raises.

    Appends a report entry to `stages` and returns True if the step committed.
    """
    entry = {"stage": name, "ok": False}
    t = DB.Transaction(fam_doc, "MCP: {}".format(name))
    collector = None
    try:
        t.Start()
        collector = attach_failure_collector(t)
        detail = step()
        status = t.Commit()
        if status == DB.TransactionStatus.Committed:
            entry["ok"] = True
            if detail:
                entry["detail"] = detail
        else:
            entry["error"] = "Revit rolled this step back ({})".format(status)
    except Exception as e:
        try:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
        except Exception:
            pass
        entry["error"] = str(e) or type(e).__name__
        entry["traceback"] = traceback.format_exc()
    if collector is not None and collector.messages:
        entry["revit_messages"] = collector.messages
    stages.append(entry)
    return entry["ok"]


# --- Geometry ---------------------------------------------------------------


def _make_box_extrusion(fam_doc, w, d, h):
    """Rectangular extrusion centred on the origin, from z=0 up to h."""
    hx = w / 2.0
    hy = d / 2.0
    corners = [
        DB.XYZ(-hx, -hy, 0),
        DB.XYZ(hx, -hy, 0),
        DB.XYZ(hx, hy, 0),
        DB.XYZ(-hx, hy, 0),
    ]
    loop = DB.CurveArray()
    for i in range(4):
        loop.Append(DB.Line.CreateBound(corners[i], corners[(i + 1) % 4]))
    profile = DB.CurveArrArray()
    profile.Append(loop)
    plane = DB.Plane.CreateByNormalAndOrigin(DB.XYZ(0, 0, 1), DB.XYZ(0, 0, 0))
    sketch_plane = DB.SketchPlane.Create(fam_doc, plane)
    extrusion = fam_doc.FamilyCreate.NewExtrusion(True, profile, sketch_plane, h)
    fam_doc.Regenerate()
    return extrusion


def _extents(element):
    bb = element.get_BoundingBox(None)
    if bb is None:
        raise RuntimeError("Revit could not measure the box")
    return bb.Min, bb.Max


def _size(element, axis):
    low, high = _extents(element)
    return getattr(high, axis) - getattr(low, axis)


def _center(element, axis):
    low, high = _extents(element)
    return (getattr(high, axis) + getattr(low, axis)) / 2.0


def _flex_check(fam_doc, fm, param, base_value, element, axis, keep_centered=False):
    """Set param to 125 %, measure, restore. Raise if the box did not follow."""
    name = param.Definition.Name
    target = base_value * _FLEX_FACTOR
    fm.Set(param, target)
    fam_doc.Regenerate()
    measured = _size(element, axis)
    centered = abs(_center(element, axis)) < _TOLERANCE_FT
    fm.Set(param, base_value)
    fam_doc.Regenerate()
    restored = _size(element, axis)
    if abs(measured - target) > _TOLERANCE_FT:
        raise RuntimeError(
            "{} did not change the box: expected {:.1f} mm, measured {:.1f} mm".format(
                name, ft_to_mm(target), ft_to_mm(measured)
            )
        )
    if abs(restored - base_value) > _TOLERANCE_FT:
        raise RuntimeError(
            "{} did not return to {:.1f} mm (measured {:.1f} mm)".format(
                name, ft_to_mm(base_value), ft_to_mm(restored)
            )
        )
    if keep_centered and not centered:
        raise RuntimeError("{} changed the box but it did not stay centred".format(name))
    return "{} {:.0f} -> {:.0f} -> {:.0f} mm".format(
        name, ft_to_mm(base_value), ft_to_mm(measured), ft_to_mm(restored)
    )


def _length_param(fm, name):
    """Return the type parameter `name`, creating it as a Length if needed."""
    try:
        existing = fm.get_Parameter(name)
    except Exception:
        existing = None
    if existing is not None:
        return existing
    return fm.AddParameter(name, DB.GroupTypeId.Geometry, DB.SpecTypeId.Length, False)


def _plan_view(fam_doc):
    for view in DB.FilteredElementCollector(fam_doc).OfClass(DB.ViewPlan):
        try:
            if not view.IsTemplate and view.ViewType == DB.ViewType.FloorPlan:
                return view
        except Exception:
            continue
    return None


def _side_of_face(face):
    """'left'/'right'/'front'/'back' for a vertical box face, else None."""
    normal = getattr(face, "FaceNormal", None)
    origin = getattr(face, "Origin", None)
    if normal is None or origin is None:
        return None
    if abs(abs(normal.X) - 1.0) < 1e-6:
        return "right" if origin.X > 0 else "left"
    if abs(abs(normal.Y) - 1.0) < 1e-6:
        return "back" if origin.Y > 0 else "front"
    return None


def _side_faces(extrusion):
    """Face references of the four vertical box sides, keyed by side."""
    options = DB.Options()
    options.ComputeReferences = True
    faces = {}
    for geom in extrusion.get_Geometry(options):
        if not isinstance(geom, DB.Solid) or geom.Faces.Size == 0:
            continue
        for face in geom.Faces:
            side = _side_of_face(face)
            if side and side not in faces and face.Reference is not None:
                faces[side] = face.Reference
    return faces


def _center_planes(fam_doc, own_planes):
    """The template's Center (Left/Right) and Center (Front/Back) planes."""
    own_ids = set(p.Id.ToString() for p in own_planes)
    left_right = None
    front_back = None
    for rp in DB.FilteredElementCollector(fam_doc).OfClass(DB.ReferencePlane):
        if rp.Id.ToString() in own_ids:
            continue
        normal = rp.Normal
        bubble = rp.BubbleEnd
        if left_right is None and abs(abs(normal.X) - 1.0) < 1e-6 and abs(bubble.X) < 1e-6:
            left_right = rp
        elif front_back is None and abs(abs(normal.Y) - 1.0) < 1e-6 and abs(bubble.Y) < 1e-6:
            front_back = rp
    return left_right, front_back


def _dimension(create, view, refs, start, end):
    array = DB.ReferenceArray()
    for ref in refs:
        array.Append(ref)
    return create.NewDimension(view, DB.Line.CreateBound(start, end), array)


# --- Steps ------------------------------------------------------------------


def _core_step(fam_doc, type_name, w, d, h, box):
    fm = fam_doc.FamilyManager
    # A new family from a template has no type, and FamilyManager.Set()
    # fails with "There is no current type" until one exists.
    if fm.CurrentType is None:
        fm.NewType(type_name)
    box["extrusion"] = _make_box_extrusion(fam_doc, w, d, h)
    return "family type and {:.0f} x {:.0f} x {:.0f} mm box".format(
        ft_to_mm(w), ft_to_mm(d), ft_to_mm(h)
    )


def _height_step(fam_doc, extrusion, h):
    fm = fam_doc.FamilyManager
    p_height = _length_param(fm, "Height")
    fm.Set(p_height, h)
    end_param = extrusion.get_Parameter(DB.BuiltInParameter.EXTRUSION_END_PARAM)
    if end_param is None:
        raise RuntimeError("the extrusion has no End parameter")
    fm.AssociateElementParameterToFamilyParameter(end_param, p_height)
    fam_doc.Regenerate()
    return _flex_check(fam_doc, fm, p_height, h, extrusion, "Z")


def _width_depth_step(fam_doc, extrusion, w, d, planes):
    fm = fam_doc.FamilyManager
    create = fam_doc.FamilyCreate
    view = _plan_view(fam_doc)
    if view is None:
        raise RuntimeError("the family has no floor plan view to dimension in")

    hx = w / 2.0
    hy = d / 2.0
    reach = max(w, d)
    up = DB.XYZ(0, 0, 1)
    planes["left"] = create.NewReferencePlane(
        DB.XYZ(-hx, -hy - reach, 0), DB.XYZ(-hx, hy + reach, 0), up, view
    )
    planes["right"] = create.NewReferencePlane(
        DB.XYZ(hx, -hy - reach, 0), DB.XYZ(hx, hy + reach, 0), up, view
    )
    planes["front"] = create.NewReferencePlane(
        DB.XYZ(-hx - reach, -hy, 0), DB.XYZ(hx + reach, -hy, 0), up, view
    )
    planes["back"] = create.NewReferencePlane(
        DB.XYZ(-hx - reach, hy, 0), DB.XYZ(hx + reach, hy, 0), up, view
    )
    for side in _SIDES:
        try:
            planes[side].Name = side.capitalize()
        except Exception:
            pass
    fam_doc.Regenerate()

    faces = _side_faces(extrusion)
    missing = [s for s in _SIDES if s not in faces]
    if missing:
        raise RuntimeError("could not find the box faces: {}".format(", ".join(missing)))
    for side in _SIDES:
        create.NewAlignment(view, planes[side].GetReference(), faces[side])
    fam_doc.Regenerate()

    p_width = _length_param(fm, "Width")
    p_depth = _length_param(fm, "Depth")
    fm.Set(p_width, w)
    fm.Set(p_depth, d)

    gap = reach / 2.0
    width_dim = _dimension(
        create,
        view,
        [planes["left"].GetReference(), planes["right"].GetReference()],
        DB.XYZ(-hx, -hy - gap, 0),
        DB.XYZ(hx, -hy - gap, 0),
    )
    width_dim.FamilyLabel = p_width
    depth_dim = _dimension(
        create,
        view,
        [planes["front"].GetReference(), planes["back"].GetReference()],
        DB.XYZ(hx + gap, -hy, 0),
        DB.XYZ(hx + gap, hy, 0),
    )
    depth_dim.FamilyLabel = p_depth
    fam_doc.Regenerate()

    return "; ".join(
        [
            _flex_check(fam_doc, fm, p_width, w, extrusion, "X"),
            _flex_check(fam_doc, fm, p_depth, d, extrusion, "Y"),
        ]
    )


def _centering_step(fam_doc, extrusion, w, d, planes):
    fm = fam_doc.FamilyManager
    create = fam_doc.FamilyCreate
    view = _plan_view(fam_doc)
    center_lr, center_fb = _center_planes(fam_doc, [planes[s] for s in _SIDES])
    if center_lr is None or center_fb is None:
        raise RuntimeError("the template's centre reference planes were not found")

    hx = w / 2.0
    hy = d / 2.0
    gap = max(w, d)
    eq_x = _dimension(
        create,
        view,
        [planes["left"].GetReference(), center_lr.GetReference(), planes["right"].GetReference()],
        DB.XYZ(-hx, -hy - gap, 0),
        DB.XYZ(hx, -hy - gap, 0),
    )
    eq_x.AreSegmentsEqual = True
    eq_y = _dimension(
        create,
        view,
        [planes["front"].GetReference(), center_fb.GetReference(), planes["back"].GetReference()],
        DB.XYZ(hx + gap, -hy, 0),
        DB.XYZ(hx + gap, hy, 0),
    )
    eq_y.AreSegmentsEqual = True
    fam_doc.Regenerate()

    return "; ".join(
        [
            _flex_check(fam_doc, fm, fm.get_Parameter("Width"), w, extrusion, "X", True),
            _flex_check(fam_doc, fm, fm.get_Parameter("Depth"), d, extrusion, "Y", True),
        ]
    )


# --- Saving and loading -----------------------------------------------------


class _OverwriteFamily(DB.IFamilyLoadOptions):
    def OnFamilyFound(self, familyInUse, overwriteParameterValues):
        overwriteParameterValues.Value = True
        return True

    def OnSharedFamilyFound(self, sharedFamily, familyInUse, source, overwriteParameterValues):
        source.Value = DB.FamilySource.Family
        overwriteParameterValues.Value = True
        return True


def _load_into_project(fam_doc, doc):
    """Load the family into doc. Returns (family, error_text)."""
    options = _OverwriteFamily()
    # Loading from a family document normally runs with no open transaction
    # in the project. If Revit asks for one instead, retry inside one.
    try:
        return fam_doc.LoadFamily(doc, options), None
    except Exception as first_error:
        first = str(first_error) or type(first_error).__name__
    t = DB.Transaction(doc, "Load family via MCP")
    try:
        t.Start()
        family = fam_doc.LoadFamily(doc, options)
        t.Commit()
        return family, None
    except Exception as second_error:
        try:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
        except Exception:
            pass
        second = str(second_error) or type(second_error).__name__
        return None, "without a transaction: {}; inside a transaction: {}".format(first, second)


# --- Routes -----------------------------------------------------------------


def register_family_creation_routes(api):
    """Register all family-authoring routes with the API."""

    @api.route("/list_family_templates/", methods=["GET"])
    def list_family_templates(doc):
        """List .rft family templates and the one create_parametric_box uses."""
        try:
            app = _get_app(doc)
            paths = collect_template_paths(_template_roots(app))
            return routes.make_response(
                data={
                    "status": "success",
                    "tool_version": TOOL_VERSION,
                    "selected_template": pick_generic_model_template(paths),
                    "generic_model_templates": generic_model_candidates(paths, 20),
                    "count": len(paths),
                    "templates": sorted(paths)[:100],
                }
            )
        except Exception as e:
            logger.error("list_family_templates failed: {}".format(str(e)))
            return _error(str(e) or type(e).__name__, 500, traceback=traceback.format_exc())

    @api.route("/create_parametric_box/", methods=["POST"])
    def create_parametric_box(doc, request):
        """Author a NEW box family (Generic Model, metric), save it and load it.

        Expected request data (all dimensions in MILLIMETRES):
        {
            "family_name": "TestBox",
            "width": 600, "depth": 400, "height": 900,
            "parametric": true,
            "load_into_project": true,
            "save_path": "optional absolute .rfa path",
            "template_path": "optional absolute .rft path"
        }
        """
        try:
            app = _get_app(doc)
            data = _parse_request(request)
            if data is None:
                return _error("No JSON object in the request body", 400)

            family_name = _safe_file_name(data.get("family_name") or "MCP_Parametric_Box")
            width_mm = float(data.get("width", 600))
            depth_mm = float(data.get("depth", 400))
            height_mm = float(data.get("height", 900))
            parametric = bool(data.get("parametric", True))
            load_into_project = bool(data.get("load_into_project", True))
            for label, value in (("width", width_mm), ("depth", depth_mm), ("height", height_mm)):
                if value <= 0:
                    return _error("{} must be greater than 0".format(label), 400)

            save_path = data.get("save_path") or os.path.join(
                os.environ.get("TEMP", r"C:\Temp"), "{}.rfa".format(family_name)
            )
            save_dir = os.path.dirname(save_path)
            if save_dir and not os.path.isdir(save_dir):
                os.makedirs(save_dir)

            # ---- Template: exact file name, never a substring match -------
            template = data.get("template_path")
            if template:
                if not os.path.isfile(template):
                    return _error("template_path does not exist: {}".format(template), 400)
            else:
                paths = collect_template_paths(_template_roots(app))
                template = pick_generic_model_template(paths)
                if not template:
                    return _error(
                        "Metric Generic Model.rft was not found. Pass template_path.",
                        404,
                        generic_model_templates=generic_model_candidates(paths),
                    )
            if is_conceptual_template(template):
                return _error(
                    "{} is an adaptive or mass template; Revit does not allow a plain "
                    "extrusion there. Use Metric Generic Model.rft.".format(os.path.basename(template)),
                    400,
                    template_used=template,
                )

            logger.info("Creating family '{}' from {}".format(family_name, template))
            fam_doc = app.NewFamilyDocument(template)
            if fam_doc is None:
                return _error("Revit could not open the template", 500, template_used=template)

            w = mm_to_ft(width_mm)
            d = mm_to_ft(depth_mm)
            h = mm_to_ft(height_mm)
            stages = []
            box = {}
            planes = {}
            try:
                if not _run_stage(
                    fam_doc, "core", lambda: _core_step(fam_doc, family_name, w, d, h, box), stages
                ):
                    return _error(
                        "Could not create the box: {}".format(stages[-1].get("error")),
                        500,
                        template_used=template,
                        stages=stages,
                    )
                extrusion = box["extrusion"]

                flex = "off"
                if parametric:
                    flex = {"Height": "static", "Width": "static", "Depth": "static", "centered": False}
                    if _run_stage(fam_doc, "height", lambda: _height_step(fam_doc, extrusion, h), stages):
                        flex["Height"] = "flexes"
                    if _run_stage(
                        fam_doc,
                        "width_depth",
                        lambda: _width_depth_step(fam_doc, extrusion, w, d, planes),
                        stages,
                    ):
                        flex["Width"] = "flexes"
                        flex["Depth"] = "flexes"
                        if _run_stage(
                            fam_doc,
                            "centering",
                            lambda: _centering_step(fam_doc, extrusion, w, d, planes),
                            stages,
                        ):
                            flex["centered"] = True

                warnings = []
                for entry in stages:
                    if not entry["ok"]:
                        warnings.append("{} step failed: {}".format(entry["stage"], entry.get("error")))

                saved_to = None
                try:
                    save_options = DB.SaveAsOptions()
                    save_options.OverwriteExistingFile = True
                    fam_doc.SaveAs(save_path, save_options)
                    saved_to = save_path
                except Exception as save_error:
                    warnings.append("Saving failed: {}".format(str(save_error)))

                loaded = False
                family_in_project = None
                if load_into_project and doc is not None:
                    family, load_error = _load_into_project(fam_doc, doc)
                    if family is not None:
                        loaded = True
                        family_in_project = family.Name
                    else:
                        warnings.append("Loading into the project failed: {}".format(load_error))
            finally:
                try:
                    fam_doc.Close(False)
                except Exception:
                    pass

            done = saved_to is not None and (loaded or not load_into_project)
            if parametric:
                flexing = [k for k in ("Height", "Width", "Depth") if flex[k] == "flexes"]
                flex_text = ", ".join(flexing) + " flex" if flexing else "nothing flexes"
            else:
                flex_text = "parametric off"
            summary = "{} {:.0f} x {:.0f} x {:.0f} mm: {}; saved: {}; loaded into project: {}.".format(
                family_name, width_mm, depth_mm, height_mm, flex_text,
                "yes" if saved_to else "no", "yes" if loaded else "no",
            )

            result = {
                "status": "success" if done else "partial",
                "summary": summary,
                "tool_version": TOOL_VERSION,
                "family_name": family_name,
                "family_in_project": family_in_project,
                "template_used": template,
                "size_mm": {"width": width_mm, "depth": depth_mm, "height": height_mm},
                "origin": "centre of the bottom face",
                "parametric": flex,
                "saved_to": saved_to,
                "loaded_into_project": loaded,
                "stages": stages,
            }
            if warnings:
                result["warnings"] = warnings
            return routes.make_response(data=result)

        except Exception as e:
            logger.error("create_parametric_box failed: {}".format(str(e)))
            return _error(str(e) or type(e).__name__, 500, traceback=traceback.format_exc())

    logger.info("Family creation routes registered successfully")
