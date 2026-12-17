# PDF to Bangla (Vercel)
Deploy: push this folder to GitHub -> Vercel -> Import. No settings needed (vercel.json is included).
Local test: pip install -r requirements.txt && python -c "import importlib.util as u;s=u.spec_from_file_location('m','api/index.py');m=u.module_from_spec(s);s.loader.exec_module(m);m.app.run(port=5000)"
