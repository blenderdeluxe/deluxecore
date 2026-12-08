"""Prueba del operador "Convertir materiales" del addon.

    blender -b escenas/materiales.blend --python tools/test_convertir.py

Carga el addon, corre el operador y comprueba que cada material quedo con un
Principled conectado a la salida (y con los valores que tenia el arbol).
"""
import importlib.util
import os

import bpy

AQUI = os.path.dirname(os.path.abspath(__file__))
espec = importlib.util.spec_from_file_location(
    "blendtrace_addon", os.path.join(AQUI, "blendtrace_addon.py"))
addon = importlib.util.module_from_spec(espec)
espec.loader.exec_module(addon)
addon.register()

antes = {}
for mat in bpy.data.materials:
    if mat.use_nodes:
        salida = mat.node_tree.get_output_node("ALL")
        nodo = addon._origen(salida.inputs["Surface"]) if salida else None
        antes[mat.name] = nodo.type if nodo else "-"

bpy.ops.blendtrace.convertir_materiales()

mal = []
for mat in bpy.data.materials:
    if not mat.use_nodes:
        continue
    salida = mat.node_tree.get_output_node("ALL")
    nodo = addon._origen(salida.inputs["Surface"]) if salida else None
    tipo = nodo.type if nodo else "-"
    print("CONVERTIDO %-12s antes=%-14s ahora=%s" % (mat.name, antes.get(mat.name), tipo))
    if tipo != "BSDF_PRINCIPLED":
        mal.append(mat.name)

# Los valores tienen que sobrevivir: el vidrio queda con transmision 1 y el
# emisor con su fuerza.
vidrio = bpy.data.materials.get("Vidrio")
emisor = bpy.data.materials.get("Emisor")
if vidrio:
    b = addon._origen(vidrio.node_tree.get_output_node("ALL").inputs["Surface"])
    t = b.inputs["Transmission Weight"].default_value
    print("VIDRIO transmision=%.2f ior=%.2f rough=%.3f" % (
        t, b.inputs["IOR"].default_value, b.inputs["Roughness"].default_value))
    if t < 0.99:
        mal.append("Vidrio sin transmision")
if emisor:
    b = addon._origen(emisor.node_tree.get_output_node("ALL").inputs["Surface"])
    e = b.inputs["Emission Strength"].default_value
    print("EMISOR fuerza=%.2f" % e)
    if e < 5.0:
        mal.append("Emisor sin fuerza")

addon.unregister()
print("CONVERTIR_OK", not mal, mal)
