async def test_views_and_assets_do_not_depend_on_working_directory(
    admin, monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    for url in ("/", "/photos/", "/tools/", "/tools/calc", "/manage/photos/upload"):
        response = await admin.get(url)
        assert response.status_code == 200
        assert "<!DOCTYPE html>" in response.text
    script = await admin.get("/static/js/photo-upload.js")
    assert script.status_code == 200
    assert "showOpenFilePicker" in script.text
