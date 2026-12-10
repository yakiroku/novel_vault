def test_top_page_renders_search_form():
    from app import app

    client = app.test_client()
    response = client.get("/")

    assert response.status_code == 200
    assert b'name="q"' in response.data
    assert b'name="sort"' in response.data
    assert "小説検索".encode() in response.data
